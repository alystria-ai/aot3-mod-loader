// The exe of the running game: what AOT3 Hook and the AOT3 AI plugin read, check and patch. Identical copy in both source folders.
#pragma once
#include <windows.h>

static HMODULE GameExe() { return GetModuleHandleA(NULL); }
