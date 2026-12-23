// A stand-in for AOT3.exe for the file mod tests (test_filemods.py). Like the game it imports DirectInput8Create from dinput8.dll,
// so Windows loads the Mod Loader beside it before main runs, and it reads files only through its own imports: CreateFileW,
// CreateFileA (overlapped, like the game's streaming reader), ReadFile, GetOverlappedResult, FindFirstFileW, FindFirstFileExW,
// FindNextFileW, FindClose, GetFileAttributesW and MFCreateFile. Each argument is one command, each prints one JSON line:
//   read:<path>  reada:<path>  write:<path>  stat:<path>  attr:<path>  list:<pattern>  listex:<pattern>  mf:<path>
//   mount:<order>[:<hash>,<hash>...]   lists .\asset\archive like the game, mounts every file with the archive magic in the order
//                                      (nocase, case, upper or none), a later archive's entry wins, prints the asked entries
// Arguments that do not start with a command are ignored (--disable-modloader).
#define WIN32_LEAN_AND_MEAN
#define _CRT_SECURE_NO_WARNINGS
#include <windows.h>
#include <mfapi.h>
#include <mfidl.h>
#include <stdio.h>
#include <stdint.h>
#include <string>
#include <vector>
#include <map>
#include <algorithm>

extern "C" HRESULT WINAPI DirectInput8Create(HINSTANCE, DWORD, REFIID, LPVOID*, LPUNKNOWN);

static std::string Utf8(const std::wstring& w) {
    if (w.empty()) return std::string();
    int n = WideCharToMultiByte(CP_UTF8, 0, w.c_str(), (int)w.size(), NULL, 0, NULL, NULL);
    std::string s(n, '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.c_str(), (int)w.size(), &s[0], n, NULL, NULL);
    return s;
}
static std::wstring Wide(const char* s) {
    int n = MultiByteToWideChar(CP_UTF8, 0, s, -1, NULL, 0);
    std::wstring w(n ? n - 1 : 0, L'\0');
    if (n > 1) MultiByteToWideChar(CP_UTF8, 0, s, -1, &w[0], n);
    return w;
}
static std::string Esc(const std::string& s) {
    std::string o;
    for (unsigned char c : s) {
        if (c == '"' || c == '\\') { o += '\\'; o += (char)c; }
        else if (c < 0x20 || c > 0x7E) { char b[8]; sprintf(b, "\\u%04x", c); o += b; }
        else o += (char)c;
    }
    return o;
}
static uint64_t Fnv(const uint8_t* d, size_t n) {
    uint64_t h = 0xCBF29CE484222325ull;
    for (size_t i = 0; i < n; i++) { h ^= d[i]; h *= 0x100000001B3ull; }
    return h;
}
static std::string Hex(const uint8_t* d, size_t n) {
    std::string o;
    char b[4];
    for (size_t i = 0; i < n; i++) { sprintf(b, "%02x", d[i]); o += b; }
    return o;
}
static void PrintData(const char* cmd, const std::string& path, bool ok, DWORD err, const std::vector<uint8_t>& d) {
    std::string head(d.begin(), d.begin() + std::min<size_t>(d.size(), 48));
    printf("{\"cmd\": \"%s\", \"path\": \"%s\", \"ok\": %s, \"error\": %lu, \"size\": %u, \"head\": \"%s\", \"fnv\": \"%016llx\"}\n", cmd,
           Esc(path).c_str(), ok ? "true" : "false", err, (unsigned)d.size(), Esc(head).c_str(), (unsigned long long)Fnv(d.data(), d.size()));
}

static bool ReadAllHandle(HANDLE h, std::vector<uint8_t>& out) {
    LARGE_INTEGER sz;
    if (!GetFileSizeEx(h, &sz)) return false;
    out.resize((size_t)sz.QuadPart);
    DWORD got = 0;
    return out.empty() || (ReadFile(h, out.data(), (DWORD)out.size(), &got, NULL) && got == out.size());
}

static void CmdRead(const std::string& p) {
    std::vector<uint8_t> d;
    HANDLE h = CreateFileW(Wide(p.c_str()).c_str(), GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    DWORD err = h == INVALID_HANDLE_VALUE ? GetLastError() : 0;
    bool ok = h != INVALID_HANDLE_VALUE && ReadAllHandle(h, d);
    if (h != INVALID_HANDLE_VALUE) CloseHandle(h);
    PrintData("read", p, ok, err, d);
}

// the game's streaming reader: CreateFileA with FILE_FLAG_OVERLAPPED, ReadFile with an OVERLAPPED offset, GetOverlappedResult
static void CmdReadA(const std::string& p) {
    std::vector<uint8_t> d;
    HANDLE h = CreateFileA(p.c_str(), GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_FLAG_OVERLAPPED | FILE_ATTRIBUTE_NORMAL, NULL);
    DWORD err = h == INVALID_HANDLE_VALUE ? GetLastError() : 0;
    bool ok = false;
    if (h != INVALID_HANDLE_VALUE) {
        LARGE_INTEGER sz;
        ok = GetFileSizeEx(h, &sz) != 0;
        d.resize(ok ? (size_t)sz.QuadPart : 0);
        size_t done = 0;
        while (ok && done < d.size()) {
            OVERLAPPED ov = {};
            ov.Offset = (DWORD)done;
            ov.hEvent = CreateEventW(NULL, TRUE, FALSE, NULL);
            DWORD want = (DWORD)std::min<size_t>(d.size() - done, 4096), got = 0;
            BOOL r = ReadFile(h, d.data() + done, want, NULL, &ov);
            if (!r && GetLastError() != ERROR_IO_PENDING) ok = false;
            else if (!GetOverlappedResult(h, &ov, &got, TRUE) || got == 0) ok = false;
            CloseHandle(ov.hEvent);
            done += got;
        }
        CloseHandle(h);
    }
    PrintData("reada", p, ok, err, d);
}

static void CmdWrite(const std::string& p) {
    HANDLE h = CreateFileW(Wide(p.c_str()).c_str(), GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    DWORD err = h == INVALID_HANDLE_VALUE ? GetLastError() : 0, put = 0;
    bool ok = h != INVALID_HANDLE_VALUE && WriteFile(h, "written by the game", 19, &put, NULL);
    if (h != INVALID_HANDLE_VALUE) CloseHandle(h);
    printf("{\"cmd\": \"write\", \"path\": \"%s\", \"ok\": %s, \"error\": %lu}\n", Esc(p).c_str(), ok ? "true" : "false", err);
}

static void CmdStat(const std::string& p) {
    WIN32_FIND_DATAW fd;
    HANDLE h = FindFirstFileW(Wide(p.c_str()).c_str(), &fd);
    if (h == INVALID_HANDLE_VALUE) { printf("{\"cmd\": \"stat\", \"path\": \"%s\", \"ok\": false, \"error\": %lu}\n", Esc(p).c_str(), GetLastError()); return; }
    FindClose(h);
    printf("{\"cmd\": \"stat\", \"path\": \"%s\", \"ok\": true, \"name\": \"%s\", \"size\": %u}\n", Esc(p).c_str(), Esc(Utf8(fd.cFileName)).c_str(), fd.nFileSizeLow);
}

static void CmdAttr(const std::string& p) {
    DWORD a = GetFileAttributesW(Wide(p.c_str()).c_str());
    printf("{\"cmd\": \"attr\", \"path\": \"%s\", \"ok\": %s, \"attr\": %lu}\n", Esc(p).c_str(), a != INVALID_FILE_ATTRIBUTES ? "true" : "false", a);
}

struct Item { std::wstring name; uint64_t size; bool dir; };

static bool List(const std::wstring& pat, bool ex, std::vector<Item>& out, DWORD* err) {
    WIN32_FIND_DATAW fd;
    HANDLE h = ex ? FindFirstFileExW(pat.c_str(), FindExInfoBasic, &fd, FindExSearchNameMatch, NULL, FIND_FIRST_EX_LARGE_FETCH)
                  : FindFirstFileW(pat.c_str(), &fd);
    if (h == INVALID_HANDLE_VALUE) { *err = GetLastError(); return false; }
    do {
        if (!wcscmp(fd.cFileName, L".") || !wcscmp(fd.cFileName, L"..")) continue;
        out.push_back({ fd.cFileName, ((uint64_t)fd.nFileSizeHigh << 32) | fd.nFileSizeLow, (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) != 0 });
    } while (FindNextFileW(h, &fd));
    *err = GetLastError();
    FindClose(h);
    return true;
}

static void CmdList(const std::string& p, bool ex) {
    std::vector<Item> items;
    DWORD err = 0;
    bool ok = List(Wide(p.c_str()), ex, items, &err);
    printf("{\"cmd\": \"%s\", \"path\": \"%s\", \"ok\": %s, \"error\": %lu, \"items\": [", ex ? "listex" : "list", Esc(p).c_str(), ok ? "true" : "false", err);
    for (size_t i = 0; i < items.size(); i++)
        printf("%s[\"%s\", %llu, %s]", i ? ", " : "", Esc(Utf8(items[i].name)).c_str(), (unsigned long long)items[i].size, items[i].dir ? "true" : "false");
    printf("]}\n");
}

static void CmdMf(const std::string& p) {
    std::vector<uint8_t> d;
    HRESULT hr = MFStartup(MF_VERSION, MFSTARTUP_LITE);
    IMFByteStream* bs = NULL;
    if (SUCCEEDED(hr)) hr = MFCreateFile(MF_ACCESSMODE_READ, MF_OPENMODE_FAIL_IF_NOT_EXIST, MF_FILEFLAGS_NONE, Wide(p.c_str()).c_str(), &bs);
    if (SUCCEEDED(hr)) {
        QWORD len = 0;
        bs->GetLength(&len);
        d.resize((size_t)len);
        ULONG got = 0;
        if (len) hr = bs->Read(d.data(), (ULONG)len, &got);
        d.resize(got);
        bs->Release();
    }
    MFShutdown();
    PrintData("mf", p, SUCCEEDED(hr), (DWORD)hr, d);
}

// The game's way to mount archives (AOT3.exe 0x34c4da0): list asset\archive, then every file that starts with the magic
// 0x9186A482, a later archive's entry wins over an earlier one with the same hash.
static void CmdMount(const std::string& arg) {
    std::string mode = arg, want;
    size_t c = arg.find(':');
    if (c != std::string::npos) { mode = arg.substr(0, c); want = arg.substr(c + 1); }
    std::vector<uint64_t> hashes;
    for (size_t p = 0; p < want.size();) {
        size_t q = want.find(',', p);
        if (q == std::string::npos) q = want.size();
        hashes.push_back(_strtoui64(want.substr(p, q - p).c_str(), NULL, 16));
        p = q + 1;
    }
    std::vector<Item> items;
    DWORD err = 0;
    List(L".\\asset\\archive\\*", false, items, &err);
    std::vector<std::wstring> names;
    for (auto& it : items) if (!it.dir) names.push_back(it.name);
    if (mode == "nocase") std::sort(names.begin(), names.end(), [](const std::wstring& a, const std::wstring& b) { return _wcsicmp(a.c_str(), b.c_str()) < 0; });
    if (mode == "case") std::sort(names.begin(), names.end());
    if (mode == "upper") std::sort(names.begin(), names.end(), [](std::wstring a, std::wstring b) {
        for (auto& x : a) x = towupper(x);
        for (auto& x : b) x = towupper(x);
        return a < b;
    });
    struct Where { std::wstring arc; uint64_t off, size; };
    std::map<uint64_t, Where> map;
    std::vector<std::wstring> mounted;
    size_t total = 0;
    for (const auto& n : names) {
        std::wstring path = L"./asset/archive/" + n;
        HANDLE h = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
        if (h == INVALID_HANDLE_VALUE) continue;
        uint8_t head[32];
        DWORD got = 0;
        if (ReadFile(h, head, 32, &got, NULL) && got == 32 && *(uint32_t*)head == 0x9186A482u) {
            uint32_t count = *(uint32_t*)(head + 0x14);
            uint64_t toff = *(uint64_t*)(head + 0x18);
            std::vector<uint8_t> t((size_t)count * 32);
            LARGE_INTEGER at;
            at.QuadPart = (LONGLONG)toff;
            SetFilePointerEx(h, at, NULL, FILE_BEGIN);
            if (ReadFile(h, t.data(), (DWORD)t.size(), &got, NULL) && got == t.size()) {
                mounted.push_back(n);
                for (uint32_t i = 0; i < count; i++) {
                    uint64_t hh = *(uint64_t*)&t[i * 32], sz = *(uint64_t*)&t[i * 32 + 16], off = *(uint64_t*)&t[i * 32 + 24];
                    map[hh] = { n, off, sz };
                    total++;
                }
            }
        }
        CloseHandle(h);
    }
    printf("{\"cmd\": \"mount\", \"order\": \"%s\", \"listed\": [", mode.c_str());
    for (size_t i = 0; i < names.size(); i++) printf("%s\"%s\"", i ? ", " : "", Esc(Utf8(names[i])).c_str());
    printf("], \"mounted\": [");
    for (size_t i = 0; i < mounted.size(); i++) printf("%s\"%s\"", i ? ", " : "", Esc(Utf8(mounted[i])).c_str());
    printf("], \"total\": %u, \"entries\": {", (unsigned)total);
    for (size_t i = 0; i < hashes.size(); i++) {
        auto it = map.find(hashes[i]);
        printf("%s\"%016llx\": ", i ? ", " : "", (unsigned long long)hashes[i]);
        if (it == map.end()) { printf("null"); continue; }
        std::vector<uint8_t> d((size_t)it->second.size);
        HANDLE h = CreateFileW((L"./asset/archive/" + it->second.arc).c_str(), GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, 0, NULL);
        DWORD got = 0;
        if (h != INVALID_HANDLE_VALUE) {
            LARGE_INTEGER at;
            at.QuadPart = (LONGLONG)it->second.off;
            SetFilePointerEx(h, at, NULL, FILE_BEGIN);
            if (!d.empty()) ReadFile(h, d.data(), (DWORD)d.size(), &got, NULL);
            CloseHandle(h);
        }
        d.resize(got);
        printf("{\"arc\": \"%s\", \"size\": %u, \"hex\": \"%s\"}", Esc(Utf8(it->second.arc)).c_str(), (unsigned)d.size(), Hex(d.data(), d.size()).c_str());
    }
    printf("}}\n");
}

int main(int argc, char** argv) {
    static const GUID none = {};
    if (argc > 100000) DirectInput8Create(NULL, 0x800, none, NULL, NULL);   // never runs, keeps the import of dinput8.dll
    printf("{\"cmd\": \"start\", \"loader\": %s}\n", GetModuleHandleW(L"dinput8.dll") ? "true" : "false");
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        size_t c = a.find(':');
        if (c == std::string::npos) continue;
        std::string cmd = a.substr(0, c), rest = a.substr(c + 1);
        if (cmd == "read") CmdRead(rest);
        else if (cmd == "reada") CmdReadA(rest);
        else if (cmd == "write") CmdWrite(rest);
        else if (cmd == "stat") CmdStat(rest);
        else if (cmd == "attr") CmdAttr(rest);
        else if (cmd == "list") CmdList(rest, false);
        else if (cmd == "listex") CmdList(rest, true);
        else if (cmd == "mf") CmdMf(rest);
        else if (cmd == "mount") CmdMount(rest);
        fflush(stdout);
    }
    return 0;
}
