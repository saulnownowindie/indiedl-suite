#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fix_musosoup_linux.py — Correcciones Windows → Linux para MusoSoup.

Uso:
    cd "/mnt/HDD1TB/2026/nov/Laburo/Scripts/guiones"
    python3 fix_musosoup_linux.py
"""
import shutil
from pathlib import Path







def backup(p: Path):
    if not p.exists(): return
    bak = p.with_name(p.name + ".bak")
    if not bak.exists():
        shutil.copy2(p, bak); print(f"  backup → {bak.name}")


def patch_ui(path: Path):
    if not path.exists(): print(f"  ⚠ no existe {path.name}"); return
    t = path.read_text(encoding="utf-8"); o = t

    # 1) _play_audio
    old = ('    def _play_audio(self, path):\n'
           '        try:\n'
           '            os.startfile(path)\n'
           '        except Exception as e:\n'
           '            print("Error al abrir audio:", e)')
    new = ('    def _play_audio(self, path):\n'
           '        try:\n'
           '            if os.name == "nt":\n'
           '                os.startfile(path)\n'
           '            elif sys.platform == "darwin":\n'
           '                subprocess.Popen(["open", path])\n'
           '            else:\n'
           '                subprocess.Popen(["xdg-open", path])\n'
           '        except Exception as e:\n'
           '            print("Error al abrir audio:", e)')
    if old in t: t = t.replace(old, new); print("  ✓ _play_audio → cross-platform")
    elif 'xdg-open' in t and '_play_audio' in t: print("  · _play_audio ya ok")
    else: print("  ⚠ _play_audio: patrón no encontrado")

    # 2) _font_file
    old = ('def _font_file(*names):\n'
           '    for name in names:\n'
           '        path = "C:/Windows/Fonts/" + name\n'
           '        try:\n'
           '            with open(path, "rb"): return path\n'
           '        except Exception: continue\n'
           '    return None')
    new = ('def _font_file(*names):\n'
           '    mapping = {\n'
           '        "seguibl.ttf": ("Noto Sans:black", "DejaVu Sans:bold", "Liberation Sans:bold"),\n'
           '        "ariblk.ttf":  ("Noto Sans:black", "DejaVu Sans:bold", "Liberation Sans:bold"),\n'
           '        "arialbd.ttf": ("Noto Sans:bold",  "DejaVu Sans:bold", "Liberation Sans:bold"),\n'
           '    }\n'
           '    if os.name == "nt":\n'
           '        for name in names:\n'
           '            p = "C:/Windows/Fonts/" + name\n'
           '            try:\n'
           '                with open(p, "rb"): return p\n'
           '            except Exception: continue\n'
           '        return None\n'
           '    for name in names:\n'
           '        for pattern in mapping.get(name.lower(), ()):\n'
           '            try:\n'
           '                out = subprocess.check_output(\n'
           '                    ["fc-match", "-f", "%{file}", pattern],\n'
           '                    text=True, timeout=3,\n'
           '                ).strip()\n'
           '                if out and os.path.exists(out):\n'
           '                    return out\n'
           '            except Exception:\n'
           '                continue\n'
           '    return None')
    if old in t: t = t.replace(old, new); print("  ✓ _font_file → fontconfig")
    elif 'fc-match' in t: print("  · _font_file ya ok")
    else: print("  ⚠ _font_file: patrón no encontrado")

    # 3) init_fonts
    old = ('    F_BLACK = pick("Segoe UI Black", "Arial Black", "Segoe UI", "Arial")\n'
           '    F_SEMI = pick("Segoe UI Semibold", "Segoe UI", "Arial")\n'
           '    F_BODY = pick("Segoe UI", "Arial")\n'
           '    F_MONO = pick("Consolas", "Cascadia Mono", "Courier New")')
    new = ('    F_BLACK = pick("Segoe UI Black", "Inter Black", "Noto Sans Black",\n'
           '                   "DejaVu Sans Bold", "Liberation Sans Bold", "Arial Black", "Arial")\n'
           '    F_SEMI = pick("Segoe UI Semibold", "Inter SemiBold", "Noto Sans SemiBold",\n'
           '                  "DejaVu Sans", "Liberation Sans", "Segoe UI", "Arial")\n'
           '    F_BODY = pick("Segoe UI", "Inter", "Noto Sans", "DejaVu Sans",\n'
           '                  "Liberation Sans", "Arial")\n'
           '    F_MONO = pick("Consolas", "Cascadia Mono", "JetBrains Mono",\n'
           '                  "Fira Code", "DejaVu Sans Mono", "Liberation Mono", "Courier New")')
    if old in t: t = t.replace(old, new); print("  ✓ init_fonts → candidatos Linux")
    elif "DejaVu Sans Bold" in t: print("  · init_fonts ya ok")
    else: print("  ⚠ init_fonts: patrón no encontrado")

    if t != o: path.write_text(t, encoding="utf-8")


def patch_diario(path: Path):
    if not path.exists(): print(f"  ⚠ no existe {path.name}"); return
    t = path.read_text(encoding="utf-8"); o = t

    # 1) ctypes.windll
    old = ('try:\n'
           '    import ctypes\n'
           '    ctypes.windll.shcore.SetProcessDpiAwareness(1)\n'
           'except Exception:\n'
           '    pass')
    new = ('if os.name == "nt":\n'
           '    try:\n'
           '        import ctypes\n'
           '        ctypes.windll.shcore.SetProcessDpiAwareness(1)\n'
           '    except Exception:\n'
           '        pass')
    if old in t: t = t.replace(old, new); print("  ✓ ctypes.windll → guard os.name")
    elif 'if os.name == "nt":' in t and 'shcore' in t: print("  · ctypes.windll ya ok")
    else: print("  ⚠ ctypes.windll: patrón no encontrado")

    # 2) win32com
    old = ('        try:\n'
           '            import win32com.client\n'
           '            word=win32com.client.Dispatch(\'Word.Application\'); word.Visible=False')
    new = ('        if os.name == "nt":\n'
           '          try:\n'
           '            import win32com.client\n'
           '            word=win32com.client.Dispatch(\'Word.Application\'); word.Visible=False')
    if old in t: t = t.replace(old, new); print("  ✓ win32com → guard os.name")
    elif 'if os.name == "nt":' in t and 'win32com' in t: print("  · win32com ya ok")
    else: print("  ⚠ win32com: patrón no encontrado (no crítico)")

    if t != o: path.write_text(t, encoding="utf-8")


def patch_organizador(path: Path):
    """BUG CRÍTICO: import PyPDF2, pero el .bat instala pypdf.
       En Linux explota al importar el módulo."""
    if not path.exists(): print(f"  ⚠ no existe {path.name}"); return
    t = path.read_text(encoding="utf-8"); o = t

    # 1) import PyPDF2 → try/except con pypdf fallback
    old = 'import PyPDF2\n'
    new = ('try:\n'
           '    import PyPDF2\n'
           'except ImportError:\n'
           '    import pypdf as PyPDF2\n')
    if old in t and 'import pypdf as PyPDF2' not in t:
        t = t.replace(old, new, 1); print("  ✓ import PyPDF2 → fallback pypdf (FIX CRÍTICO)")
    elif 'import pypdf as PyPDF2' in t:
        print("  · import PyPDF2 ya tenía fallback")
    else:
        print("  ⚠ import PyPDF2: patrón no encontrado")

    if t != o: path.write_text(t, encoding="utf-8")


def main():
    here = Path(__file__).parent.resolve()
    print(f"📁 Base: {here}\n")

    print("── Backups ──")
    for name in ("musosoup_ui.py", "musosoup_diario.py", "organizador_inteligente.py"):
        backup(here / name)

    print("\n── musosoup_ui.py ──")
    patch_ui(here / "musosoup_ui.py")

    print("\n── musosoup_diario.py ──")
    patch_diario(here / "musosoup_diario.py")

    print("\n── organizador_inteligente.py ──")
    patch_organizador(here / "organizador_inteligente.py")

    print("\n✓ Listo.")
    print("\nPróximo paso: editar musosoup_config.json (destino VACÍO).")
    print("Después:")
    print("  source .venv/bin/activate.fish")
    print("  python3 -c 'import musosoup_ui, musosoup_diario, organizador_inteligente; print(\"OK\")'")


if __name__ == "__main__":
    main()
