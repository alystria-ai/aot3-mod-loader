// Never shipped. The test build of AOT3 Hook in test_input.py gets this file in the place of gamefront.h: the stand-in game says whether
// it is "in front", so the in front rules can be tested without ever taking the real foreground.
#pragma once
#include <windows.h>

static volatile LONG g_testFront = 0;
extern "C" __declspec(dllexport) void __cdecl AOT3HookTest_SetFront(int on) { g_testFront = on ? 1 : 0; }
static bool GameIsForeground() { return g_testFront != 0; }
