# SPDX-License-Identifier: GPL-2.0-only
CC ?= cc
CFLAGS ?= -O2
WARN = -std=c11 -Wall -Wextra -Werror
BUILD ?= build
DEMO = $(BUILD)/akita-enroll-demo
CLIENT = $(BUILD)/akita-enroll-client

.PHONY: all check preview client client-preview
all: $(DEMO)

$(DEMO): demo.c gtk.c panel.c entry.c session.c entry.h panel.h session.h
	mkdir -p "$(BUILD)"
	$(CC) $(CFLAGS) $(WARN) demo.c gtk.c panel.c entry.c session.c -o "$@" \
		$$(pkg-config --cflags --libs gtk+-3.0 pangocairo) -lm

client: $(CLIENT)

$(CLIENT): demo.c client.c gtk.c panel.c entry.c entry.h panel.h session.h
	mkdir -p "$(BUILD)"
	$(CC) $(CFLAGS) $(WARN) -DAKITA_FIRST_BOOT demo.c client.c gtk.c panel.c entry.c -o "$@" \
		$$(pkg-config --cflags --libs gtk+-3.0 pangocairo) -lm

check: check.c entry.c session.c entry.h session.h
	mkdir -p "$(BUILD)"
	$(CC) $(CFLAGS) $(WARN) check.c entry.c session.c -o "$(BUILD)/check"
	"$(BUILD)/check"

preview: preview.c panel.c panel.h entry.h
	mkdir -p "$(BUILD)"
	$(CC) $(CFLAGS) $(WARN) preview.c panel.c -o "$(BUILD)/preview" \
		$$(pkg-config --cflags --libs pangocairo) -lm
	cd "$(BUILD)" && ./preview

client-preview: preview.c panel.c panel.h entry.h
	mkdir -p "$(BUILD)"
	$(CC) $(CFLAGS) $(WARN) -DAKITA_FIRST_BOOT preview.c panel.c -o "$(BUILD)/client-preview" \
		$$(pkg-config --cflags --libs pangocairo) -lm
	cd "$(BUILD)" && ./client-preview

.PHONY: check-client
check-client: check-client.c client.c entry.c entry.h session.h
	mkdir -p "$(BUILD)"
	$(CC) $(CFLAGS) $(WARN) -DAKITA_FIRST_BOOT check-client.c client.c entry.c -o "$(BUILD)/check-client"
	"$(BUILD)/check-client"
