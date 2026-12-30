// SPDX-License-Identifier: GPL-2.0-only
// The Rust ABI uses actual UTF-8. JNI string functions use modified UTF-8.
#include <jni.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "../mm_chat.h"

#define LIMIT 32768
#ifdef MM_TEST_PEER
#define BRIDGE(name) Java_org_manjaro_mobile_chat_TestPeer_##name
#else
#define BRIDGE(name) Java_org_manjaro_mobile_chat_Bridge_##name
#endif

static jint submit(JNIEnv *env, jbyteArray input, int32_t (*call)(const char *)) {
    if (!input) return -1;
    jsize n = (*env)->GetArrayLength(env, input);
    if (n <= 0 || n > LIMIT) return -1;
    char *buf = malloc((size_t)n + 1);
    if (!buf) return -1;
    (*env)->GetByteArrayRegion(env, input, 0, n, (jbyte *)buf);
    jint status = -1;
    if (!(*env)->ExceptionCheck(env) && !memchr(buf, 0, (size_t)n)) {
        buf[n] = 0;
        status = call(buf);
    }
    for (jsize i = 0; i < n; ++i) ((volatile char *)buf)[i] = 0;
    free(buf);
    return status;
}

JNIEXPORT jint JNICALL BRIDGE(start)(JNIEnv *env, jclass cls, jbyteArray input) {
    (void)cls;
#ifdef MM_VOICE
    if (mm_voice_version() != 1) return -1;
#endif
    return submit(env, input, mm_start);
}

JNIEXPORT jint JNICALL BRIDGE(command)(JNIEnv *env, jclass cls, jbyteArray input) {
    (void)cls;
    return submit(env, input, mm_command);
}

JNIEXPORT jbyteArray JNICALL BRIDGE(poll)(JNIEnv *env, jclass cls) {
    (void)cls;
    char *event = mm_poll();
    if (!event) return NULL;
    size_t n = strnlen(event, LIMIT + 1);
    if (n > LIMIT) n = 0;  // An invalid event is distinguishable from an empty queue.
    jbyteArray bytes = (*env)->NewByteArray(env, (jsize)n);
    if (bytes && n) {
        (*env)->SetByteArrayRegion(env, bytes, 0, (jsize)n, (const jbyte *)event);
    }
    mm_free(event);
    return bytes;
}

JNIEXPORT void JNICALL BRIDGE(stop)(JNIEnv *env, jclass cls) {
    (void)env;
    (void)cls;
    mm_stop();
}
