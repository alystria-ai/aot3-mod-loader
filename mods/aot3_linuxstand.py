"""Lets the mods be imported on a machine without Windows, for tests only (aot3_testguard.py loads it there, nothing ships it).

The mods bind Windows functions when they are imported. Elsewhere those names are missing, so not one test of such a file could run.
This gives the names: a library whose functions all answer 0 ("it did not work"), a tkinter without a screen, winreg without a key, and a
Popen that ignores the flags against console windows. A test that needs a real answer of Windows belongs in a class with
@unittest.skipUnless(os.name == "nt", ...), or patches the function itself."""
import atexit
import ctypes
import importlib.machinery
import os
import signal
import subprocess
import sys
import types


class Function:
    """One function of a Windows library: takes everything, answers 0."""
    argtypes = restype = errcheck = None

    def __init__(self, name):
        self.__name__ = name

    def __call__(self, *a, **kw):
        return 0


class Library:
    def __init__(self, name="", *a, **kw):
        self._name = name

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        fn = Function(name)
        setattr(self, name, fn)
        return fn

    def __getitem__(self, name):
        return getattr(self, str(name))


class Loader:
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        lib = Library(name)
        setattr(self, name, lib)
        return lib

    def LoadLibrary(self, name):
        return Library(name)


def _ctypes():
    for name in ("WinDLL", "OleDLL"):
        if not hasattr(ctypes, name):
            setattr(ctypes, name, Library)
    for name in ("windll", "oledll"):
        if not hasattr(ctypes, name):
            setattr(ctypes, name, Loader())
    if not hasattr(ctypes, "WINFUNCTYPE"):
        ctypes.WINFUNCTYPE = lambda res, *args, **kw: ctypes.CFUNCTYPE(res, *args)
    if not hasattr(ctypes, "get_last_error"):
        ctypes.get_last_error = lambda: 0
        ctypes.set_last_error = lambda code: 0
        ctypes.GetLastError = lambda: 0
        ctypes.FormatError = lambda code=0: "error %s" % code
        ctypes.WinError = lambda code=None, descr=None: OSError(code or 0, descr or "no Windows here")
    if not hasattr(ctypes, "HRESULT"):
        ctypes.HRESULT = ctypes.c_long


def _tkinter():
    try:
        import tkinter  # noqa: F401
        return
    except ImportError:
        for name in [n for n in sys.modules if n.split(".")[0] == "tkinter"]:
            del sys.modules[name]
    tk = types.ModuleType("tkinter")
    tk.__path__ = []

    class TclError(Exception):
        pass

    class Widget:
        def __init__(self, *a, **kw):
            raise TclError("no display on this machine")

    tk.TclError = TclError
    tk.TkVersion = 8.6
    for name in ("Tk", "Toplevel", "Misc", "Wm", "Widget", "Frame", "Label", "Button", "Canvas", "Entry", "Text", "Scrollbar", "PhotoImage", "Menu",
                 "Checkbutton", "Radiobutton", "Listbox", "Scale", "Spinbox", "PanedWindow", "LabelFrame", "Message"):
        setattr(tk, name, type(name, (Widget,), {}))
    for name in ("Variable", "StringVar", "IntVar", "DoubleVar", "BooleanVar"):
        setattr(tk, name, type(name, (Widget,), {}))
    for name in ("LEFT", "RIGHT", "TOP", "BOTTOM", "BOTH", "X", "Y", "END", "INSERT", "NORMAL", "DISABLED", "W", "E", "N", "S", "NW", "NE", "SW", "SE", "CENTER",
                 "WORD", "NONE", "CHAR", "FLAT", "SOLID", "RAISED", "SUNKEN", "HORIZONTAL", "VERTICAL", "ALL", "HIDDEN", "YES", "NO", "SEL", "ROUND"):
        setattr(tk, name, name.lower())
    tk.__spec__ = importlib.machinery.ModuleSpec("tkinter", None, is_package=True)     # find_spec asks for it
    sys.modules["tkinter"] = tk
    for sub, names in (("font", ("Font", "families", "nametofont")), ("ttk", ("Style", "Frame", "Scrollbar", "Combobox")), ("messagebox", ("showinfo", "showerror", "askyesno")),
                       ("filedialog", ("askopenfilename", "askdirectory"))):
        mod = types.ModuleType("tkinter." + sub)
        for name in names:
            setattr(mod, name, type(name, (Widget,), {}))
        setattr(tk, sub, mod)
        sys.modules["tkinter." + sub] = mod


def _registry():
    if "winreg" in sys.modules:
        return
    reg = types.ModuleType("winreg")
    for i, name in enumerate(("HKEY_CURRENT_USER", "HKEY_LOCAL_MACHINE", "HKEY_CLASSES_ROOT", "KEY_READ", "KEY_WRITE", "KEY_SET_VALUE", "KEY_WOW64_32KEY", "KEY_WOW64_64KEY",
                              "REG_SZ", "REG_DWORD", "REG_EXPAND_SZ")):
        setattr(reg, name, i + 1)

    def missing(*a, **kw):
        raise FileNotFoundError(2, "no registry on this machine")
    for name in ("OpenKey", "OpenKeyEx", "CreateKey", "CreateKeyEx", "QueryValueEx", "QueryInfoKey", "EnumKey", "EnumValue", "SetValueEx", "DeleteValue", "DeleteKey"):
        setattr(reg, name, missing)
    reg.CloseKey = lambda key: None
    reg.HKEYType = object
    sys.modules["winreg"] = reg
    crt = types.ModuleType("msvcrt")
    crt.LK_LOCK, crt.LK_NBLCK, crt.LK_UNLCK, crt.LK_RLCK = 1, 2, 0, 3
    crt.locking = lambda fd, mode, n: None
    crt.get_osfhandle = lambda fd: fd
    crt.open_osfhandle = lambda handle, flags: handle
    crt.kbhit = lambda: False
    crt.getwch = lambda: ""
    crt.setmode = lambda fd, mode: 0
    sys.modules.setdefault("msvcrt", crt)


def _processes():
    for name, value in (("CREATE_NO_WINDOW", 0x08000000), ("CREATE_NEW_PROCESS_GROUP", 0x200), ("DETACHED_PROCESS", 8), ("BELOW_NORMAL_PRIORITY_CLASS", 0x4000),
                        ("IDLE_PRIORITY_CLASS", 0x40), ("NORMAL_PRIORITY_CLASS", 0x20), ("HIGH_PRIORITY_CLASS", 0x80), ("CREATE_BREAKAWAY_FROM_JOB", 0x01000000),
                        ("STARTF_USESHOWWINDOW", 1), ("SW_HIDE", 0)):
        if not hasattr(subprocess, name):
            setattr(subprocess, name, value)
    if not hasattr(subprocess, "STARTUPINFO"):
        subprocess.STARTUPINFO = type("STARTUPINFO", (), {"dwFlags": 0, "wShowWindow": 0})
    if not hasattr(signal, "CTRL_BREAK_EVENT"):
        signal.CTRL_BREAK_EVENT = signal.SIGTERM
    if not hasattr(os, "startfile"):
        os.startfile = lambda path, *a: None
    start = subprocess.Popen.__init__
    if getattr(start, "_aot3_linux", False):
        return

    def init(self, *a, creationflags=0, startupinfo=None, **kw):
        start(self, *a, **kw)
    init._aot3_linux = True
    subprocess.Popen.__init__ = init


def _absent():
    """Two files never leave the developer's PC, their own tests neither, and here the modules that import them get an empty one:
    omni_amd.py names the variable that picks a graphics card (the card on the office machine is a colleague's). None as its status means that OmniVoice
    for AMD is off.
    targetpick.py quotes a player. Game State only makes a Keeper at import, a test that picks a target is marked @here."""
    def picks(*a, **kw):
        raise AssertionError("targetpick.py stays on the developer's PC, mark this test @here")
    names = {"omni_amd": {"status_object": lambda *a: None, "manager": lambda *a: None},
             "targetpick": {"Keeper": type("Keeper", (), {"forget": lambda self: None}), "choose": picks}}

    class Last:
        @staticmethod
        def find_spec(name, path=None, target=None):       # asked only after every folder was looked through
            return importlib.machinery.ModuleSpec(name, Last) if name in names else None

        @staticmethod
        def create_module(spec):
            return None

        @staticmethod
        def exec_module(mod):
            vars(mod).update(names[mod.__name__])
    sys.meta_path.append(Last)


def missed(stayed):
    """A run that looked for one of these files (paths, scripts/run-tests.mjs gives them in AOT3_STAYED) or for a built .dll or .exe of the repository
    ends with code 3 when the test file itself names it. They hold private or game data and never leave the developer's PC, so such a test runs there."""
    root, gone, real = os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + os.sep, set(), os.stat

    def note(path):
        if isinstance(path, (str, os.PathLike)):
            path = os.path.abspath(os.fspath(path))
            if path.startswith(root) and "__pycache__" not in path:
                gone.add(path[len(root):])

    def held(path):
        return isinstance(path, (str, os.PathLike)) and os.path.abspath(os.fspath(path))[len(root):] in stayed

    def stat(path, *a, **kw):
        if held(path):               # an older copy may be here
            note(path)
        try:
            return real(path, *a, **kw)
        except FileNotFoundError:
            note(path)
            raise

    def opened(event, args):
        if event == "open" and isinstance(args[0], str) and (args[1] is None or "r" in str(args[1])):
            try:
                real(args[0])
                missing = False
            except OSError:
                missing = True
            if missing or held(args[0]):
                note(args[0])

    def end():
        text = ""
        for name in sys.argv[1:]:
            if os.path.isfile(name + ".py"):
                with open(name + ".py", encoding="utf-8") as f:
                    text += f.read()
        asked = sorted(g for g in gone if os.path.basename(g) in text and (g in stayed or g.endswith((".dll", ".exe"))))
        if asked:
            sys.stderr.write("\nnot on this machine: %s\n" % ", ".join(asked[:12]))
            sys.stderr.flush()
            os._exit(3)
    os.stat = stat
    sys.addaudithook(opened)
    atexit.register(end)


def install():
    _ctypes()
    _tkinter()
    _registry()
    _processes()
    _absent()
    if os.environ.get("AOT3_STAYED"):
        missed(os.environ["AOT3_STAYED"].split(":"))
