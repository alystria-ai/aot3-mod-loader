// The log of a plugin, written by a thread of its own: opening a file on one of the game's threads can hold its frame for 100 ms when the
// PC is busy. Before StartLogThread a line is written at once. Used by AOT3 Hook and the AOT3 AI plugin. Identical copy in both source folders.
#pragma once
#include <windows.h>
#include <stdio.h>
#include <string>

static void LogWrite(const char* lines);              // the plugin's own: adds whole lines to its file
static SRWLOCK g_logLock = SRWLOCK_INIT;            // g_logWaiting, held for a moment
static SRWLOCK g_logWriting = SRWLOCK_INIT;         // one writer at a time
static std::string g_logWaiting;
static HANDLE volatile g_logEvent = NULL;

// leaving: the game ends, its other threads are gone and one may have held a lock, so nothing waits. A line leaves the list only once it is
// written: a thread that ends in the middle loses none.
static void LogFlush(bool leaving) {
    if (leaving) {
        if (TryAcquireSRWLockExclusive(&g_logLock) && !g_logWaiting.empty()) LogWrite(g_logWaiting.c_str());
        return;
    }
    AcquireSRWLockExclusive(&g_logWriting);
    AcquireSRWLockExclusive(&g_logLock);
    std::string lines = g_logWaiting;
    ReleaseSRWLockExclusive(&g_logLock);
    if (!lines.empty()) {
        LogWrite(lines.c_str());
        AcquireSRWLockExclusive(&g_logLock);
        g_logWaiting.erase(0, lines.size());
        ReleaseSRWLockExclusive(&g_logLock);
    }
    ReleaseSRWLockExclusive(&g_logWriting);
}

static void LogLine(const char* text) {
    SYSTEMTIME st;
    GetLocalTime(&st);
    char at[24];
    sprintf_s(at, "%02d:%02d:%02d.%03d ", st.wHour, st.wMinute, st.wSecond, st.wMilliseconds);
    AcquireSRWLockExclusive(&g_logLock);
    g_logWaiting.append(at).append(text).append("\n");
    ReleaseSRWLockExclusive(&g_logLock);
    if (g_logEvent) SetEvent(g_logEvent);
    else LogFlush(false);
}

static DWORD WINAPI LogThread(LPVOID) {
    while (WaitForSingleObject(g_logEvent, INFINITE) == WAIT_OBJECT_0) LogFlush(false);
    return 0;
}

static void StartLogThread() {
    if (g_logEvent) return;
    g_logEvent = CreateEventW(NULL, FALSE, FALSE, NULL);
    HANDLE t = g_logEvent ? CreateThread(NULL, 0, LogThread, NULL, 0, NULL) : NULL;
    if (t) CloseHandle(t);
    else g_logEvent = NULL;
}
