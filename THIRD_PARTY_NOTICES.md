# Third-party notices

The AOT3 mods use the software and models below. Each one keeps its own licence. The copy of each licence that comes with a package is in that package's folder, and every item names its source, so you can check the terms yourself. The AOT3 mods do not change any of them unless the notes say so. Attack on Titan 3 and its assets are not part of any AOT3 download and remain the property of their owners.

## Python packages

Installed into the AOT3 runtime from `requirements.lock.txt`, with exact versions and hashes. Each package's licence file is in its `*.dist-info` folder under `runtime\python\Lib\site-packages`.

| Package | Version | Licence | Source |
|---|---|---|---|
| onnxruntime | 1.31.1 | MIT (Microsoft) | https://github.com/microsoft/onnxruntime |
| numpy | 2.5.5 | BSD-3-Clause (bundled parts under their own permissive licences) | https://github.com/numpy/numpy |
| sounddevice | 0.5.6 | MIT (bundles PortAudio, under its own MIT-style licence) | https://github.com/spatialaudio/python-sounddevice |
| Pillow | 12.3.0 | MIT-CMU (HPND) | https://github.com/python-pillow/Pillow |

The other packages in the lock are dependencies of the ones above (for example cffi, flatbuffers, packaging and protobuf). They are all under their own permissive licences, which their `*.dist-info` folders state.

## Python

The setup installs Python 3.12 for the AOT3 runtime. Python is under the Python Software Foundation licence: https://docs.python.org/3/license.html
