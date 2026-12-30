// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include "session.h"
#include <fcntl.h>
#include <stddef.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

enum { SUPERVISOR_FD = 3 };

/* The trusted launcher creates the pair as root and forks the UI directly.
 * SO_PEERCRED identifies the creator. The supervisor separately checks the
 * sender's post-drop credentials on the packet with SO_PASSCRED. */
static int supervisor(int fd)
{
#ifdef __linux__
    struct sockaddr_un local, remote;
    socklen_t local_len = sizeof(local), remote_len = sizeof(remote);
    struct ucred peer;
    socklen_t peer_len = sizeof(peer);
    int type;
    socklen_t type_len = sizeof(type);
    if (getsockopt(fd, SOL_SOCKET, SO_TYPE, &type, &type_len) ||
        type_len != sizeof(type) || type != SOCK_SEQPACKET ||
        getsockname(fd, (struct sockaddr *)&local, &local_len) ||
        getpeername(fd, (struct sockaddr *)&remote, &remote_len) ||
        local_len != offsetof(struct sockaddr_un, sun_path) ||
        remote_len != offsetof(struct sockaddr_un, sun_path) ||
        local.sun_family != AF_UNIX || remote.sun_family != AF_UNIX ||
        getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &peer_len) ||
        peer_len != sizeof(peer) || peer.uid != 0 ||
        peer.pid <= 1 || peer.pid != getppid())
        return -1;
    return fcntl(fd, F_SETFD, FD_CLOEXEC) || fcntl(fd, F_SETFL, O_NONBLOCK) ||
           shutdown(fd, SHUT_RD);
#else
    (void)fd;
    return -1;
#endif
}

int run_client(int (*ui)(int))
{
    if (supervisor(SUPERVISOR_FD))
        return ERROR_EXIT;
    int result = ui(SUPERVISOR_FD);
    if (close(SUPERVISOR_FD))
        return ERROR_EXIT;
    return result;
}
