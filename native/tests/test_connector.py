# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic Akita sysfs and libdrm results. No graphics device or library needed."""
import ctypes as ct
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import connector


class QueryTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.drm = self.root / "sys/class/drm"
        self.driver = self.root / "sys/bus/platform/drivers/gs-decon"
        self.driver.mkdir(parents=True)
        self.card = self.drm / "card1"
        (self.card / "device").mkdir(parents=True)
        (self.card / "device/driver").symlink_to(self.driver)
        (self.card / "dev").write_bytes(b"226:1\n")
        self.panel = self.drm / "card1-DSI-1"
        self.panel.mkdir()
        (self.drm / "card0-Unknown-1").mkdir()
        (self.panel / "connector_id").write_bytes(b"51\n")
        (self.panel / "status").write_bytes(b"unknown\n")
        (self.panel / "modes").write_bytes(b"")
        for name, data in (("proc/device-tree/compatible", b"google,zuma-akita\0google,zuma\0"),
                           ("proc/cmdline", b"console=null\n"),
                           ("run/akita/transport", b"akita usb0 169.254.42.1\n")):
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)

        self.node = self.root / "dev/dri/card1"
        self.node.parent.mkdir(parents=True)
        self.node.touch()
        self.info = SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=os.makedev(226, 1))
        original = Path.lstat
        self.start_patch(patch.object(Path, "lstat", lambda path: self.info if path == self.node else original(path)))
        self.api = SimpleNamespace(open=Mock(return_value=45), fstat=Mock(return_value=self.info), close=Mock(),
                                   makedev=os.makedev, O_RDWR=os.O_RDWR, O_NOFOLLOW=os.O_NOFOLLOW,
                                   O_CLOEXEC=os.O_CLOEXEC)
        self.start_patch(patch.object(connector, "os", self.api))
        self.library = self.start_patch(patch.object(ct, "CDLL"))
        self.lib = self.library.return_value
        self.resources = connector._Resources(count_connectors=1, connectors=(ct.c_uint32 * 1)(51))
        self.resources_ptr = ct.pointer(self.resources)
        self.lib.drmModeGetResources.return_value = self.resources_ptr
        self.result = connector._Connector(51, 0, 16, 1, 1)
        self.result_ptr = ct.pointer(self.result)
        self.lib.drmModeGetConnector.side_effect = self.discover

    def start_patch(self, item):
        self.addCleanup(item.stop)
        return item.start()

    def discover(self, fd, identifier):
        self.assertEqual((fd, identifier), (45, 51))
        (self.panel / "status").write_bytes(b"connected\n")
        (self.panel / "modes").write_bytes(b"1080x2400\n1080x2400\n")
        return self.result_ptr

    def test_query_and_release_without_modesetting(self):
        self.assertTrue(connector.query_akita(self.root))
        self.api.open.assert_called_once_with(self.node, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
        self.api.fstat.assert_called_once_with(45)
        self.library.assert_called_once_with("libdrm.so.2")
        self.assertEqual([entry[0] for entry in self.lib.method_calls],
                         ["drmModeGetResources", "drmModeGetConnector", "drmModeFreeConnector", "drmModeFreeResources"])
        self.lib.drmModeGetResources.assert_called_once_with(45)
        self.lib.drmModeFreeConnector.assert_called_once_with(self.result_ptr)
        self.lib.drmModeFreeResources.assert_called_once_with(self.resources_ptr)
        self.api.close.assert_called_once_with(45)
        self.assertFalse(connector.query_akita(self.root))
        self.api.open.assert_called_once()

    def test_wrong_session_or_panel_never_opens(self):
        for path, data in (
            (self.root / "proc/device-tree/compatible", b"google,zuma-husky\0google,zuma\0"),
            (self.root / "proc/device-tree/compatible", b"google,zuma-akita\0google,zuma\0linux,dummy-virt\0"),
            (self.root / "run/akita/transport", b"virt eth0 10.0.2.15\n"),
            (self.root / "proc/cmdline", b"akita.lab=virt console=null"),
            (self.card / "dev", b"226:0\n"), (self.card / "dev", b"1:1\n"),
            (self.panel / "status", b"disconnected\n"), (self.panel / "status", b"connected\n"),
            (self.panel / "connector_id", b"0\n"), (self.panel / "connector_id", b"4294967296\n"),
            (self.panel / "modes", b"720x1600\n"),
        ):
            original = path.read_bytes()
            path.write_bytes(data)
            with self.subTest(path=path, data=data), self.assertRaises(ValueError):
                connector.query_akita(self.root)
            path.write_bytes(original)
        self.api.open.assert_not_called()

    def test_ambiguous_or_wrong_driver(self):
        (self.drm / "card2-DSI-1").mkdir()
        with self.assertRaisesRegex(ValueError, "DSI"):
            connector.query_akita(self.root)
        (self.drm / "card2-DSI-1").rmdir()
        second = self.drm / "card2/device/driver"
        second.parent.mkdir(parents=True)
        second.symlink_to(self.driver)
        with self.assertRaisesRegex(ValueError, "gs-decon"):
            connector.query_akita(self.root)
        second.unlink()
        link = self.card / "device/driver"
        link.unlink()
        link.symlink_to(self.root / "other/gs-decon")
        with self.assertRaisesRegex(ValueError, "gs-decon"):
            connector.query_akita(self.root)
        self.api.open.assert_not_called()

    def test_refuse_wrong_or_replaced_node(self):
        for mode, number in ((stat.S_IFREG, (226, 1)), (stat.S_IFLNK, (226, 1)),
                             (stat.S_IFCHR, (1, 1)), (stat.S_IFCHR, (226, 2))):
            self.info = SimpleNamespace(st_mode=mode, st_rdev=os.makedev(*number))
            with self.assertRaisesRegex(ValueError, "character device"):
                connector.query_akita(self.root)
        self.api.open.assert_not_called()
        self.info, self.api.fstat.return_value = self.api.fstat.return_value, self.info
        with self.assertRaisesRegex(ValueError, "character device"):
            connector.query_akita(self.root)
        self.api.close.assert_called_once_with(45)
        self.library.assert_not_called()

    def test_wrong_connector_count_or_id_does_not_probe(self):
        for count, ids in ((0, None), (2, None), (1, None), (1, (ct.c_uint32 * 1)(73))):
            self.resources.count_connectors, self.resources.connectors = count, ids
            with self.assertRaisesRegex(ValueError, "single Akita"):
                connector.query_akita(self.root)
        self.lib.drmModeGetConnector.assert_not_called()
        self.assertEqual(self.lib.drmModeFreeResources.call_count, 4)
        self.assertEqual(self.api.close.call_count, 4)

    def test_null_resources_or_connector(self):
        self.lib.drmModeGetResources.side_effect = [None, self.resources_ptr]
        self.lib.drmModeGetConnector.side_effect = [None]
        for _ in range(2):
            with self.assertRaises(ValueError):
                connector.query_akita(self.root)
        self.lib.drmModeFreeResources.assert_called_once_with(self.resources_ptr)
        self.lib.drmModeFreeConnector.assert_not_called()
        self.assertEqual(self.api.close.call_count, 2)

    def test_mismatched_connector_response(self):
        self.result.connector_type = 15
        with self.assertRaisesRegex(ValueError, "response"):
            connector.query_akita(self.root)
        self.lib.drmModeFreeConnector.assert_called_once_with(self.result_ptr)
        self.lib.drmModeFreeResources.assert_called_once_with(self.resources_ptr)
        self.api.close.assert_called_once_with(45)

    def test_require_fresh_sysfs_discovery(self):
        self.lib.drmModeGetConnector.side_effect = [self.result_ptr]
        with self.assertRaisesRegex(ValueError, "after discovery"):
            connector.query_akita(self.root)
        self.api.close.assert_called_once_with(45)
