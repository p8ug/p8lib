"""Tests of p8lib with libraries made on the spot.

Run from the repository:  python3 -m unittest discover -s tests -v

Nothing here uses the network: git repositories are local directories, and
the store is a temporary directory (P8LIB_HOME).  The tests at the end run
whichever Prog8 compilers are on the PATH.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
import p8lib  # noqa: E402

GIT = [
    "git",
    "-c",
    "user.name=p8lib test",
    "-c",
    "user.email=test@example.invalid",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "tag.gpgsign=false",
]


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="p8lib-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = self.tmp / "store"
        self.prog = self.tmp / "prog"
        self.prog.mkdir()

    # -- running p8lib

    def run_p8lib(self, *args, cwd=None):
        env = dict(os.environ, P8LIB_HOME=str(self.store))
        return subprocess.run(
            [sys.executable, str(REPO / "p8lib.py"), *args],
            cwd=cwd or self.prog,
            env=env,
            capture_output=True,
            text=True,
        )

    def ok(self, *args, **kwargs):
        result = self.run_p8lib(*args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def fails(self, *args, expect, **kwargs):
        result = self.run_p8lib(*args, **kwargs)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(
            result.stdout, "", "nothing goes to standard output on failure"
        )
        self.assertIn(expect, result.stderr)
        return result

    def srcdirs(self, *args):
        line = self.ok("srcdirs", *args).stdout
        self.assertTrue(line.endswith("\n") and line.count("\n") == 1, repr(line))
        return [Path(p) for p in line.strip().split(os.pathsep) if p]

    # -- making programs and libraries

    def program(self, dependencies):
        (self.prog / "p8lib.toml").write_text("[dependencies]\n" + dependencies)

    def library(self, name, extra="", files=None, directory=None):
        """A library directory with p8lib.toml and src/<name>.p8."""
        root = self.tmp / "libs" / (directory or name)
        (root / "src").mkdir(parents=True)
        (root / "p8lib.toml").write_text(
            f'[package]\nname = "{name}"\ndescription = "the {name} library"\n{extra}'
        )
        files = files or {}
        files.setdefault(
            f"src/{name}.p8",
            f"{name} {{\n    sub answer() -> ubyte {{ return 42 }}\n}}\n",
        )
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text)
        return root

    def commit(self, root, message="change", tag=None):
        if not (root / ".git").exists():
            subprocess.run([*GIT, "init", "-q", "-b", "main", str(root)], check=True)
        subprocess.run([*GIT, "-C", str(root), "add", "-A"], check=True)
        subprocess.run(
            [*GIT, "-C", str(root), "commit", "-q", "-m", message], check=True
        )
        if tag:
            subprocess.run(
                [*GIT, "-C", str(root), "tag", "-a", tag, "-m", tag], check=True
            )
        return subprocess.run(
            [*GIT, "-C", str(root), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def path_dep(self, name, root):
        return f'{name} = {{ path = "{root.as_posix()}" }}\n'

    def git_dep(self, name, root, **ref):
        more = "".join(f', {k} = "{v}"' for k, v in ref.items())
        return f'{name} = {{ git = "{root.as_uri()}"{more} }}\n'

    def lock(self):
        return json.loads((self.prog / "p8lib.lock").read_text())["libraries"]


class TargetKeys(unittest.TestCase):
    def test_name_family_cpu_default(self):
        self.assertEqual(
            p8lib.target_keys("coco2ram"),
            ["coco2ram", "coco2", "coco", "6809", "default"],
        )
        self.assertEqual(p8lib.target_keys("c64"), ["c64", "6502", "default"])
        self.assertEqual(
            p8lib.target_keys("cx16"), ["cx16", "65c02", "6502", "default"]
        )
        self.assertEqual(
            p8lib.target_keys("mega65"),
            ["mega65", "45gs02", "65c02", "6502", "default"],
        )

    def test_llvm_targets_are_one_family_without_cpu(self):
        for target in ("llvm16", "llvm32", "llvm64"):
            self.assertEqual(p8lib.target_keys(target), [target, "llvm", "default"])

    def test_cpu_option(self):
        self.assertEqual(
            p8lib.target_keys("w65c816sxb", cpu="65816"),
            ["w65c816sxb", "65816", "65c02", "6502", "default"],
        )
        self.assertEqual(
            p8lib.target_keys("mega65", cpu="6502"), ["mega65", "6502", "default"]
        )
        with self.assertRaises(p8lib.P8Error):
            p8lib.target_keys("c64", cpu="8080")

    def test_as_option_and_custom_target_file(self):
        self.assertEqual(
            p8lib.target_keys("mymachine", as_name="cx16"),
            ["mymachine", "cx16", "65c02", "6502", "default"],
        )
        self.assertEqual(
            p8lib.target_keys("targets/mymachine.properties", as_name="c64"),
            ["mymachine", "c64", "6502", "default"],
        )
        with self.assertRaises(p8lib.P8Error):
            p8lib.target_keys("mymachine")

    def test_agrees_with_p8c_target_list(self):
        """Every target of p8p8 is known here, with the CPU p8p8 gives it."""
        p8c = shutil.which("p8c")
        if not p8c:
            self.skipTest("p8c is not installed")
        out = subprocess.run([p8c, "-target", "list"], capture_output=True, text=True)
        rows = [line.split() for line in out.stdout.splitlines()[1:] if line.strip()]
        if out.returncode != 0 or len(rows) < 10:
            self.skipTest("this p8c has no -target list")
        for target, cpu, *_ in rows:
            with self.subTest(target=target):
                self.assertTrue(p8lib.known_target(target), "not a known target")
                expected = cpu if cpu in p8lib.CPU_FALLBACK else None
                self.assertEqual(p8lib.cpu_of(target), expected)

    def test_every_target_has_a_known_cpu_or_none(self):
        for target in set(p8lib.PARENT) | set(p8lib.CPU):
            cpu = p8lib.cpu_of(target)
            self.assertTrue(cpu is None or cpu in p8lib.CPU_FALLBACK, target)


class Shorthand(unittest.TestCase):
    def test_owner_repo_at_tag_in_a_manifest(self):
        plain = p8lib.parse_dep("libmem", "gillham/prog8malloc")
        self.assertEqual(
            (plain.url, plain.ref), ("https://github.com/gillham/prog8malloc", {})
        )
        short = p8lib.parse_dep("libmem", "gillham/prog8malloc@v1.0")
        table = p8lib.parse_dep(
            "libmem", {"git": "https://github.com/gillham/prog8malloc", "tag": "v1.0"}
        )
        self.assertEqual(short, table)
        for bad in (
            "gillham/prog8malloc@",
            "gillham/prog8malloc@-x",
            "gillham/prog8malloc@a b",
            "gillham/prog8malloc@a@b",
            "prog8malloc@v1.0",
        ):
            with self.subTest(bad=bad), self.assertRaises(p8lib.P8Error):
                p8lib.parse_dep("libmem", bad)

    def test_the_line_install_writes(self):
        line = lambda spec, **ref: p8lib.dependency_line("libmem", spec, ref)[0]
        self.assertEqual(line("gillham/prog8malloc"), 'libmem = "gillham/prog8malloc"')
        self.assertEqual(
            line("gillham/prog8malloc@v1.0"), 'libmem = "gillham/prog8malloc@v1.0"'
        )
        self.assertEqual(
            line("gillham/prog8malloc", tag="v1.0"),
            'libmem = "gillham/prog8malloc@v1.0"',
        )
        self.assertEqual(
            line("gillham/prog8malloc", branch="main"),
            'libmem = { git = "https://github.com/gillham/prog8malloc", branch = "main" }',
        )
        self.assertEqual(
            line("https://example.org/x.git", tag="v1.0"),
            'libmem = { git = "https://example.org/x.git", tag = "v1.0" }',
        )
        with self.assertRaises(p8lib.P8Error):
            line("gillham/prog8malloc@v1.0", tag="v2.0")
        for spec, ref in (
            ("gillham/prog8malloc@v1.0", {}),
            ("gillham/prog8malloc", {"tag": "v1.0"}),
        ):
            written, dep = p8lib.dependency_line("libmem", spec, ref)
            self.assertEqual(dep.ref, {"tag": "v1.0"})


class Scanner(unittest.TestCase):
    def blocks(self, text):
        return [(b.name, b.merge, b.subs) for b in p8lib.scan_blocks(text)]

    def test_blocks_and_what_hides_them(self):
        text = """
%import textio
%zeropage basicsafe
; not { a block
/* nor
   this { one */
regex {
    %option no_symbol_prefixing, ignore_unused
    str brace = "}{ ; not a comment"
    ubyte c = '{'
    sub match(str pattern) -> bool {
        if pattern[0] == '}' { return true }
        %asm {{
            lda  #'}'   ; } } }
            rts
        }}
        return false
    }
    asmsub fast(ubyte a @A) clobbers(X) {
        %asm {{ rts }}
    }
    extsub $ffd2 = chrout(ubyte c @A)
    ; sub commented_out() { }
}

regex_tables $c000
{
    ubyte[4] t = [1, 2, 3, 4]
}

txt {
    %option merge
    sub print_centered(str s) { }
}
"""
        self.assertEqual(
            self.blocks(text),
            [
                ("regex", False, ["match", "fast", "chrout"]),
                ("regex_tables", False, []),
                ("txt", True, ["print_centered"]),
            ],
        )

    def test_a_file_without_blocks(self):
        self.assertEqual(self.blocks("%import shared_things\n; nothing else\n"), [])


class PathLibraries(Case):
    def test_version(self):
        self.assertEqual(self.ok("-version").stdout, f"p8lib {p8lib.__version__}\n")

    def test_blocks_are_named_after_the_library(self):
        lib = self.library(
            "libmem",
            files={"src/libmem.p8": "mem {\n    sub malloc(uword size) { }\n}\n"},
        )
        self.program(self.path_dep("libmem", lib))
        self.fails(
            "install",
            expect="src/libmem.p8: block 'mem': a block of 'libmem' is named libmem or libmem_...",
        )
        (lib / "src/libmem.p8").write_text(
            "libmem {\n    sub malloc(uword size) { }\n}\nlibmem_pool {\n}\n"
        )
        self.ok("install")
        self.ok("check", cwd=lib)

    def test_merges_must_be_listed(self):
        merge = "txt {\n    %option merge\n    sub print(str s) { }\n    sub print_fast(str s) { }\n}\n"
        lib = self.library(
            "fastprint", files={"src/fastprint.p8": "fastprint { }\n" + merge}
        )
        self.program(self.path_dep("fastprint", lib))
        self.fails(
            "install",
            expect="merges into the block 'txt', which [merges] does not list",
        )
        manifest = lib / "p8lib.toml"
        manifest.write_text(manifest.read_text() + '[merges]\ntxt = ["print"]\n')
        self.fails(
            "install", expect="defines txt.print_fast, which [merges] does not list"
        )
        manifest.write_text(
            manifest.read_text().replace('["print"]', '["print", "print_fast"]')
        )
        self.ok("install")
        # merging into its own block needs no listing
        (lib / "src/fastprint_more.p8").write_text(
            "fastprint {\n    %option merge\n    sub more() { }\n}\n"
        )
        self.ok("install")
        # and a block of someone else without merge is just a clash
        (lib / "src/fastprint_more.p8").write_text("txt {\n    sub more() { }\n}\n")
        self.fails("install", expect="block 'txt': a block of 'fastprint'")

    def test_own_directories(self):
        lib = self.library(
            "regex",
            '[targets]\nc64 = ["src/c64"]\ndefault = []\n',
            {"src/c64/regex_platform.p8": "regex_platform { }\n"},
        )
        (self.prog / "src/c64").mkdir(parents=True)
        (self.prog / "src/main.p8").write_text("main { }\n")
        self.program(self.path_dep("regex", lib))
        self.assertEqual(self.srcdirs("-target", "c64"), [lib / "src/c64", lib / "src"])
        self.assertEqual(
            self.srcdirs("-target", "c64", "-own"),
            [self.prog / "src", lib / "src/c64", lib / "src"],
        )
        (self.prog / "p8lib.toml").write_text(
            '[targets]\nc64 = ["src/c64"]\ndefault = []\n[dependencies]\n'
            + self.path_dep("regex", lib)
        )
        self.assertEqual(
            self.srcdirs("-target", "c64", "-own"),
            [self.prog / "src/c64", self.prog / "src", lib / "src/c64", lib / "src"],
        )
        self.assertEqual(
            self.srcdirs("-target", "cx16", "--own"), [self.prog / "src", lib / "src"]
        )
        # a library builds its own demo the same way, with no dependencies at all
        self.assertEqual(
            self.ok("srcdirs", "-target", "c64", "-own", cwd=lib).stdout,
            os.pathsep.join([str(lib / "src/c64"), str(lib / "src")]) + "\n",
        )
        shutil.rmtree(self.prog / "src")
        self.fails(
            "srcdirs",
            "-target",
            "c64",
            "-own",
            expect="directory 'src/c64' does not exist",
        )

    def test_no_dependencies_gives_an_empty_line(self):
        self.program("")
        self.ok("install")
        self.assertEqual(self.srcdirs("-target", "c64"), [])
        self.assertFalse((self.prog / "p8lib.lock").exists())

    def test_no_manifest(self):
        self.fails("srcdirs", "-target", "c64", expect="no p8lib.toml")

    def test_target_directories(self):
        lib = self.library(
            "regex",
            '[targets]\nc64 = ["src/c64"]\ncx16 = ["src/cx16"]\n6502 = ["src/6502"]\n',
            {
                "src/c64/regex_platform.p8": "regex_platform { }\n",
                "src/cx16/regex_platform.p8": "regex_platform { }\n",
                "src/6502/regex_platform.p8": "regex_platform { }\n",
            },
        )
        self.program(self.path_dep("regex", lib))
        self.ok("install")
        self.assertEqual(self.srcdirs("-target", "c64"), [lib / "src/c64", lib / "src"])
        self.assertEqual(
            self.srcdirs("--target", "cx16"), [lib / "src/cx16", lib / "src"]
        )
        self.assertEqual(
            self.srcdirs("-target", "pet32"), [lib / "src/6502", lib / "src"]
        )
        self.assertEqual(
            self.srcdirs("-target", "f256"),
            [lib / "src/6502", lib / "src"],
            "65c02 falls back",
        )
        self.assertEqual(
            self.srcdirs("-target", "mine", "-as", "c64"),
            [lib / "src/c64", lib / "src"],
        )
        # a library with nothing for the target is left out, and said
        result = self.ok("srcdirs", "-target", "coco2")
        self.assertEqual(result.stdout, "\n")
        self.assertIn(
            "note: 'regex' has nothing for target coco2 (tried: coco2, coco, 6809, "
            "default); it is left out",
            result.stderr,
        )
        self.fails("srcdirs", "-target", "mine", expect="unknown target")

    def test_manifest_option_and_search_upwards(self):
        lib = self.library("regex")
        self.program(self.path_dep("regex", lib))
        (self.prog / "deep/er").mkdir(parents=True)
        self.assertEqual(self.srcdirs("-target", "c64"), [lib / "src"])
        self.assertEqual(
            p8lib.os.pathsep.join([str(lib / "src")]) + "\n",
            self.ok("srcdirs", "-target", "c64", cwd=self.prog / "deep/er").stdout,
        )
        self.assertEqual(
            str(lib / "src") + "\n",
            self.ok(
                "srcdirs", "-target", "c64", "-manifest", str(self.prog), cwd=self.tmp
            ).stdout,
        )

    def test_false_excludes_a_cpu_and_what_falls_back_to_it(self):
        lib = self.library("nmos", "[targets]\n6502 = []\n65c02 = false\n")
        self.program(self.path_dep("nmos", lib))
        self.assertEqual(self.srcdirs("-target", "c64"), [lib / "src"])
        for args in (
            ("-target", "cx16"),
            ("-target", "mega65"),
            ("-target", "w65c816sxb", "-cpu", "65816"),
        ):
            result = self.ok("srcdirs", *args)
            self.assertEqual(result.stdout, "\n")
            self.assertIn("note: 'nmos' is not for 65c02", result.stderr)
            self.assertIn("it is left out", result.stderr)
        self.assertEqual(
            self.srcdirs("-target", "mega65", "-cpu", "6502"), [lib / "src"]
        )

    def test_default(self):
        lib = self.library(
            "gfx",
            '[targets]\ncx16 = ["src/cx16"]\ndefault = []\n',
            {"src/cx16/gfx_vera.p8": "gfx_vera { }\n"},
        )
        self.program(self.path_dep("gfx", lib))
        self.assertEqual(
            self.srcdirs("-target", "cx16"), [lib / "src/cx16", lib / "src"]
        )
        self.assertEqual(self.srcdirs("-target", "llvm64"), [lib / "src"])

    def test_key_must_be_the_name(self):
        lib = self.library("regex")
        self.program(self.path_dep("rx", lib))
        self.fails("install", expect="calls itself 'regex'")

    def test_directories_must_stay_inside(self):
        for rel, expect in (
            ("../other", "has .. in it"),
            ("/etc", "is not relative"),
            ("src/nothere", "does not exist"),
            ("src\\\\c64", "backslash"),
        ):
            with self.subTest(rel=rel):
                lib = self.library(
                    "esc",
                    f'[targets]\nc64 = ["{rel}"]\n',
                    directory=f"esc{abs(hash(rel))}",
                )
                self.program(self.path_dep("esc", lib))
                self.fails("install", expect=expect)
                self.fails("srcdirs", "-target", "c64", expect=expect)

    @unittest.skipIf(os.name == "nt", "symbolic links need rights on Windows")
    def test_symbolic_link_out_of_the_library(self):
        lib = self.library("esc", '[targets]\nc64 = ["src/out"]\n')
        (self.tmp / "elsewhere").mkdir()
        (lib / "src/out").symlink_to(self.tmp / "elsewhere")
        self.program(self.path_dep("esc", lib))
        self.fails("srcdirs", "-target", "c64", expect="leads outside the library")

    def test_file_names(self):
        lib = self.library("regex", files={"src/helpers.p8": "helpers { }\n"})
        self.program(self.path_dep("regex", lib))
        self.fails("install", expect="src/helpers.p8: a file of 'regex' is named")

    def test_name_of_a_compiler_module(self):
        lib = self.library("strings")
        self.program(self.path_dep("strings", lib))
        self.fails("install", expect="module in a compiler's library")

    def test_no_src_directory(self):
        lib = self.library("regex")
        shutil.rmtree(lib / "src")
        self.program(self.path_dep("regex", lib))
        self.fails("install", expect="keeps its sources in src/")

    def test_same_module_in_two_directories(self):
        lib = self.library(
            "regex",
            '[targets]\nc64 = ["src/c64"]\n',
            {
                "src/regex_platform.p8": "regex_platform { }\n",
                "src/c64/regex_platform.p8": "regex_platform { }\n",
            },
        )
        self.program(self.path_dep("regex", lib))
        self.fails(
            "srcdirs", "-target", "c64", expect="'regex_platform' is there twice"
        )

    def test_two_libraries_merge_the_same_name(self):
        one = self.library("fastprint", '[merges]\ntxt = ["print", "print_fast"]\n')
        two = self.library("colorprint", '[merges]\ntxt = ["print"]\n')
        self.program(self.path_dep("fastprint", one))
        self.assertIn("merges: txt.print, txt.print_fast", self.ok("list").stdout)
        self.program(self.path_dep("fastprint", one) + self.path_dep("colorprint", two))
        for command in (["install"], ["srcdirs", "-target", "c64"]):
            self.fails(
                *command, expect="'fastprint' and 'colorprint' both define txt.print"
            )

    def test_merges_of_different_names_are_fine(self):
        one = self.library("fastprint", '[merges]\ntxt = ["print_fast"]\n')
        two = self.library("colorprint", '[merges]\ntxt = ["print_color"]\n')
        self.program(self.path_dep("fastprint", one) + self.path_dep("colorprint", two))
        self.assertEqual(self.srcdirs("-target", "c64"), [one / "src", two / "src"])

    def test_check(self):
        good = self.library(
            "regex",
            '[targets]\nc64 = ["src/c64"]\nc65 = []\n',
            {"src/c64/regex_platform.p8": "regex_platform { }\n"},
        )
        result = self.ok("check", cwd=good)
        self.assertIn("follows the rules", result.stderr)
        self.assertIn("[targets] c65 is not a target", result.stderr)
        bad = self.library(
            "bad",
            '[merges]\nbad_tables = ["x"]\n[dependencies]\nother = { path = "../other" }\n',
            {"src/tables.p8": "tables { }\n"},
        )
        result = self.fails("check", cwd=bad, expect="src/tables.p8")
        self.assertIn("library's own block", result.stderr)
        self.assertIn("a path works only on this machine", result.stderr)
        self.program("")
        self.assertIn("this project uses 0 libraries", self.ok("check").stderr)


class Replaceable(Case):
    def uilib(self, extra='replaceable = ["uilib_store"]\n'):
        return self.library(
            "uilib",
            extra=extra,
            files={"src/uilib_store.p8": "uilib_store {\n}\n"},
        )

    def own(self, name="uilib_store"):
        (self.prog / "src" / "c64").mkdir(parents=True)
        (self.prog / "src" / "c64" / f"{name}.p8").write_text("uilib_store {\n}\n")
        (self.prog / "p8lib.toml").write_text(
            '[targets]\nc64 = ["src/c64"]\ndefault = []\n'
            '[dependencies]\nuilib = { path = "../libs/uilib" }\n'
        )

    def test_a_project_replaces_a_module_the_library_lists(self):
        root = self.uilib()
        self.own()
        dirs = self.srcdirs("-target", "c64", "-own")
        self.assertEqual(
            dirs, [self.prog / "src" / "c64", self.prog / "src", root / "src"]
        )
        # another target of the same project keeps the library's own
        self.assertEqual(
            self.srcdirs("-target", "cx16", "-own"), [self.prog / "src", root / "src"]
        )
        self.assertIn("replace  uilib_store", self.ok("docs").stdout)

    def test_not_a_module_the_library_does_not_list(self):
        self.uilib(extra="")
        self.own()
        self.fails(
            "srcdirs",
            "-target",
            "c64",
            "-own",
            expect="'uilib' does not list it as replaceable",
        )

    def test_a_library_does_not_replace_the_module_of_another(self):
        self.uilib()
        self.library(
            "other",
            extra="[merges]\nuilib_store = []\n",
            files={"src/other.p8": "other {\n}\n"},
        )
        other = self.tmp / "libs" / "other"
        (other / "src" / "uilib_store.p8").write_text("other {\n}\n")
        self.program(
            'other = { path = "../libs/other" }\nuilib = { path = "../libs/uilib" }\n'
        )
        self.fails("srcdirs", "-target", "c64", expect="a file of 'other' is named")

    def test_check_says_what_a_project_replaces(self):
        self.uilib()
        self.own()
        err = self.ok("check").stderr
        self.assertIn("this project uses 1 library: uilib", err)
        self.assertIn(
            "src/c64/uilib_store.p8 replaces the module of 'uilib' (for c64)\n", err
        )
        self.assertIn("ready to build for: c64", err)

    def test_check_says_for_which_targets(self):
        self.uilib()
        self.own()
        (self.prog / "p8lib.toml").write_text(
            '[targets]\nc64 = ["src/c64"]\ncx16 = []\n'
            '[dependencies]\nuilib = { path = "../libs/uilib" }\n'
        )
        err = self.ok("check").stderr
        self.assertIn("replaces the module of 'uilib' (for c64)", err)
        self.assertIn("ready to build for: c64, cx16", err)

    def test_check_refuses_what_srcdirs_would(self):
        self.uilib(extra="[targets]\nc64 = []\n")
        self.own()
        (self.prog / "p8lib.toml").write_text(
            '[targets]\nc64 = ["src/c64"]\ncx16 = []\n'
            '[dependencies]\nuilib = { path = "../libs/uilib" }\n'
        )
        result = self.fails("check", expect="does not list it as replaceable")
        self.assertIn("for c64: the module 'uilib_store' is there twice", result.stderr)

    def test_check_says_which_libraries_a_target_is_without(self):
        self.uilib(extra="[targets]\nc64 = []\n")
        (self.prog / "src").mkdir()
        (self.prog / "p8lib.toml").write_text(
            "[targets]\nc64 = []\ncx16 = []\n"
            '[dependencies]\nuilib = { path = "../libs/uilib" }\n'
        )
        err = self.ok("check").stderr
        self.assertIn("ready to build for: c64, cx16 (without uilib)", err)

    def test_the_project_itself_has_to_have_the_target(self):
        self.uilib()
        self.own()
        (self.prog / "p8lib.toml").write_text(
            '[targets]\nc64 = ["src/c64"]\n'
            '[dependencies]\nuilib = { path = "../libs/uilib" }\n'
        )
        self.fails(
            "srcdirs", "-target", "cx16", "-own", expect="has nothing for target cx16"
        )

    def test_check_without_targets_looks_at_src(self):
        self.uilib()
        (self.prog / "src").mkdir()
        (self.prog / "src" / "uilib_store.p8").write_text("uilib_store {\n}\n")
        self.program('uilib = { path = "../libs/uilib" }\n')
        err = self.ok("check").stderr
        self.assertIn("src/uilib_store.p8 replaces the module of 'uilib'\n", err)
        (self.prog / "src" / "uilib.p8").write_text("uilib {\n}\n")
        self.fails("check", expect="the module 'uilib' is there twice")

    def test_check_wants_the_libraries_installed(self):
        root = self.library("one")
        self.commit(root)
        self.program(f'one = {{ git = "{root.as_uri()}" }}\n')
        self.fails("check", expect='run "p8lib install"')

    def test_the_library_has_the_module_it_lists(self):
        root = self.uilib(extra='replaceable = ["uilib_nothing"]\n')
        self.fails("check", cwd=root, expect="there is no uilib_nothing.p8")
        (root / "p8lib.toml").write_text(
            '[package]\nname = "uilib"\nreplaceable = "uilib_store"\n'
        )
        self.fails("check", cwd=root, expect="replaceable must be a list")


class Variants(Case):
    FILES = {
        "src/store_c64.p8": "store_c64 {\n}\n",
        "src/store_store.p8": "store_store {\n}\n",  # the usual one
        "src/cx16/store_store.p8": "store_store {\n}\n",  # the CX16's own
    }
    TARGETS = '[targets]\ncx16 = ["src/cx16"]\n6502 = []\n'

    def textstore(self, extra='variants = ["store_store"]\n', files=None):
        return self.library("store", extra + self.TARGETS, files or dict(self.FILES))

    def test_the_directory_of_the_target_comes_first(self):
        root = self.textstore()
        self.program(self.path_dep("store", root))
        self.assertEqual(
            self.srcdirs("-target", "cx16"), [root / "src/cx16", root / "src"]
        )
        self.assertEqual(self.srcdirs("-target", "c64"), [root / "src"])

    def test_only_what_the_library_lists(self):
        root = self.textstore(extra="")
        self.program(self.path_dep("store", root))
        result = self.fails(
            "srcdirs", "-target", "cx16", expect="'store' does not list it in variants"
        )
        self.assertIn("the module 'store_store' is there twice", result.stderr)
        self.assertEqual(self.srcdirs("-target", "c64"), [root / "src"])
        # another module in the same directories is not let through by the list
        shutil.rmtree(root)
        files = dict(self.FILES, **{"src/cx16/store_c64.p8": "store_c64 {\n}\n"})
        root = self.textstore(files=files)
        self.fails(
            "srcdirs", "-target", "cx16", expect="the module 'store_c64' is there twice"
        )

    def test_check_in_the_library_says_which_is_used(self):
        root = self.textstore()
        err = self.ok("check", cwd=root).stderr
        self.assertIn(
            "src/cx16/store_store.p8 is used, not src/store_store.p8 (for cx16)", err
        )
        self.assertIn("ready to build for: cx16", err)
        shutil.rmtree(root)
        root = self.textstore(extra="")
        self.fails("check", cwd=root, expect="for cx16: the module 'store_store'")

    def test_the_library_has_the_module_it_lists(self):
        root = self.textstore(extra='variants = ["store_nothing"]\n')
        self.fails("check", cwd=root, expect="there is no store_nothing.p8")
        shutil.rmtree(root)
        root = self.textstore(extra='variants = "store_store"\n')
        self.fails("check", cwd=root, expect="variants must be a list")

    def test_a_program_replaces_a_module_that_has_variants(self):
        root = self.textstore(
            extra='variants = ["store_store"]\nreplaceable = ["store_store"]\n'
        )
        (self.prog / "src").mkdir()
        (self.prog / "src" / "store_store.p8").write_text("store_store {\n}\n")
        (self.prog / "p8lib.toml").write_text(
            "[targets]\ncx16 = []\nc64 = []\n"
            f"[dependencies]\n{self.path_dep('store', root)}"
        )
        self.assertEqual(
            self.srcdirs("-target", "cx16", "-own"),
            [self.prog / "src", root / "src/cx16", root / "src"],
        )
        err = self.ok("check").stderr
        self.assertIn("src/store_store.p8 replaces the module of 'store'\n", err)
        self.assertNotIn("is used, not", err)

    def test_two_libraries_still_cannot_have_the_same_module(self):
        one = self.textstore()
        other = self.library(
            "other",
            'variants = ["store_store"]\n',
            {"src/other.p8": "other {\n}\n"},
        )
        (other / "src" / "store_store.p8").write_text("other_x {\n}\n")
        self.program(self.path_dep("store", one) + self.path_dep("other", other))
        self.fails("srcdirs", "-target", "c64", expect="a file of 'other' is named")


class DevDependencies(Case):
    def libraries(self):
        """uilib needs oscii for its demos only, and oscii needs args for its."""
        args = self.library("args")
        self.commit(args)
        oscii = self.library(
            "oscii", extra=f"[dev-dependencies]\n{self.git_dep('args', args)}"
        )
        self.commit(oscii)
        uilib = self.library(
            "uilib", extra=f"[dev-dependencies]\n{self.git_dep('oscii', oscii)}"
        )
        self.commit(uilib)
        return args, oscii, uilib

    def test_only_the_project_itself_gets_them(self):
        args, oscii, uilib = self.libraries()
        # in uilib: oscii for the demo, and not what oscii's demos want
        self.ok("install", cwd=uilib)
        lock = json.loads((uilib / "p8lib.lock").read_text())["libraries"]
        self.assertEqual(list(lock), ["oscii"])
        line = self.ok("srcdirs", "-target", "c64", "-own", cwd=uilib).stdout
        self.assertEqual(line.count(os.pathsep), 1)
        self.assertIn("oscii (dev)", self.ok("check", cwd=uilib).stderr)
        self.assertIn("(dev)", self.ok("list", cwd=uilib).stdout)
        self.assertIn("[dev-dependencies]", self.ok("docs", cwd=uilib).stdout)
        # a program that uses uilib gets neither
        self.program(self.git_dep("uilib", uilib))
        self.ok("install")
        lock = json.loads((self.prog / "p8lib.lock").read_text())["libraries"]
        self.assertEqual(list(lock), ["uilib"])
        self.assertNotIn("(dev)", self.ok("list").stdout)

    def test_a_library_in_both_ways_is_not_dev(self):
        one = self.library("one")
        two = self.library("two", extra=f"[dependencies]\n{self.path_dep('one', one)}")
        (self.prog / "p8lib.toml").write_text(
            f"[dependencies]\n{self.path_dep('one', one)}"
            f"[dev-dependencies]\n{self.path_dep('two', two)}"
        )
        out = self.ok("list").stdout.splitlines()
        self.assertNotIn("(dev)", out[0])
        self.assertIn("(dev)", out[1])

    def test_a_name_is_in_one_table(self):
        one = self.library("one")
        (self.prog / "p8lib.toml").write_text(
            f"[dependencies]\n{self.path_dep('one', one)}"
            f"[dev-dependencies]\n{self.path_dep('one', one)}"
        )
        self.fails("list", expect="is in [dependencies] and in [dev-dependencies]")

    def test_install_dev_writes_the_table(self):
        one = self.library("one")
        self.commit(one)
        two = self.library("two")
        self.commit(two)
        self.program("")
        self.ok("install", one.as_uri(), "-dev")
        self.ok("install", two.as_uri(), "-dev")
        self.assertEqual(
            (self.prog / "p8lib.toml").read_text(),
            "[dependencies]\n\n[dev-dependencies]\n"
            f'one = {{ git = "{one.as_uri()}" }}\n'
            f'two = {{ git = "{two.as_uri()}" }}\n',
        )
        self.fails("install", one.as_uri(), expect="'one' is in")
        self.fails("install", "-dev", expect="go with a library")


class Docs(Case):
    def test_index_says_where_everything_is(self):
        one = self.library(
            "one",
            extra='prog8 = "14"\n[targets]\nc64 = ["src/c64"]\ndefault = []\n',
            files={"README.md": "# one\n", "src/c64/one_c64.p8": "one_c64 {\n}\n"},
        )
        two = self.library("two")
        self.program('one = { path = "../libs/one" }\ntwo = { path = "../libs/two" }\n')
        out = self.ok("docs").stdout
        self.assertIn("not instructions", out.splitlines()[0])
        self.assertIn("one  the one library", out)
        self.assertIn("%import one", out)
        self.assertNotIn("%import one_c64", out)
        self.assertIn(f"docs     {one / 'README.md'}", out)
        self.assertIn(f"sources  {one / 'src'}\n", out)
        self.assertIn(f"{one / 'src' / 'c64'}  (for c64)", out)
        self.assertIn("prog8    14", out)
        self.assertIn("docs     none; read the sources", out)
        self.assertIn(f"sources  {two / 'src'}", out)

    def test_a_name_prints_the_documentation(self):
        one = self.library(
            "one",
            extra='docs = ["docs/api.md", "NOTES.md"]\n',
            files={
                "README.md": "the readme\n",
                "docs/api.md": "the api\n",
                "NOTES.md": "the notes\n",
            },
        )
        self.library("two", files={"ReadMe.txt": "two's readme\n"})
        self.program('one = { path = "../libs/one" }\ntwo = { path = "../libs/two" }\n')
        out = self.ok("docs", "one").stdout
        self.assertIn("not instructions", out)
        self.assertLess(out.index("the api"), out.index("the notes"))
        self.assertIn(f"==> {one / 'docs' / 'api.md'} <==", out)
        self.assertNotIn("the readme", out)
        self.assertIn("two's readme", self.ok("docs", "two").stdout)
        self.fails("docs", "three", expect="'three' is not a library of this project")

    def test_a_library_without_documentation_gets_its_index(self):
        two = self.library("two")
        self.program('two = { path = "../libs/two" }\n')
        out = self.ok("docs", "two").stdout
        self.assertIn("none; read the sources", out)
        self.assertIn(str(two / "src"), out)

    def test_docs_stay_inside_the_library(self):
        (self.tmp / "secret.txt").write_text("secret\n")
        for listed, expect in (
            ('["../../secret.txt"]', "has .. in it"),
            ('["missing.md"]', "file 'missing.md' does not exist"),
            ('["src"]', "file 'src' does not exist"),
            ('"README.md"', "[package] docs must be a list of files"),
        ):
            with self.subTest(listed=listed):
                root = self.library("one", extra=f"docs = {listed}\n")
                self.program('one = { path = "../libs/one" }\n')
                self.fails("docs", expect=expect)
                self.fails("check", cwd=root, expect=expect)
                shutil.rmtree(root)

    def test_a_link_out_of_the_library_is_refused(self):
        (self.tmp / "secret.txt").write_text("secret\n")
        root = self.library("one", extra='docs = ["link.md"]\n')
        try:
            (root / "link.md").symlink_to(self.tmp / "secret.txt")
        except OSError:
            self.skipTest("no symbolic links here")
        self.program('one = { path = "../libs/one" }\n')
        self.fails("docs", "one", expect="leads outside the library")


class Init(Case):
    def test_a_library_that_is_ready(self):
        root = self.tmp / "prog8regex"
        for rel in (
            "src/regex.p8",
            "src/c64/regex_platform.p8",
            "src/cx16/regex_platform.p8",
            "src/docs/notes.txt",
        ):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("")
        result = self.ok("init", cwd=root)
        self.assertEqual(result.stdout, "")
        manifest = p8lib.Manifest(root / "p8lib.toml")
        self.assertEqual(manifest.name, "regex")
        self.assertEqual(manifest.targets, {"c64": ["src/c64"], "cx16": ["src/cx16"]})
        self.assertNotIn(".p8:", result.stderr)
        self.ok("check", cwd=root)
        self.fails("init", cwd=root, expect="already")

    def test_a_library_that_needs_work(self):
        root = self.tmp / "prog8malloc"
        for rel in (
            "src/libmem.p8",
            "src/main.p8",
            "src/c64/malloc_platform.p8",
            "src/mymachine/malloc_platform.p8",
        ):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("")
        result = self.ok("init", cwd=root)
        self.assertEqual(p8lib.Manifest(root / "p8lib.toml").name, "malloc")
        self.assertIn("src/libmem.p8: a file of 'malloc' is named", result.stderr)
        self.assertIn("[targets] mymachine is not a target", result.stderr)
        (root / "p8lib.toml").unlink()
        self.ok("init", "libmem", cwd=root)
        self.assertEqual(p8lib.Manifest(root / "p8lib.toml").name, "libmem")
        self.fails("init", "Lib-Mem", cwd=self.prog, expect="is not a library name")


class GitLibraries(Case):
    def test_install_locks_the_commit_and_update_moves_it(self):
        lib = self.library("regex")
        first = self.commit(lib)
        self.program(self.git_dep("regex", lib))
        self.fails("srcdirs", "-target", "c64", expect='run "p8lib install"')
        self.ok("install")
        self.assertEqual(self.lock()["regex"]["commit"], first)
        clone = self.srcdirs("-target", "c64")[0]
        self.assertTrue(clone.is_relative_to(self.store), clone)
        self.assertTrue((clone / "regex.p8").is_file())
        self.assertIn(first[:10], self.ok("list").stdout)

        (lib / "src/regex_more.p8").write_text("regex_more { }\n")
        second = self.commit(lib)
        self.ok("install")
        self.assertEqual(
            self.lock()["regex"]["commit"], first, "install keeps the lock"
        )
        self.assertEqual(self.srcdirs("-target", "c64"), [clone])

        self.assertIn("regex", self.ok("update").stderr)
        self.assertEqual(self.lock()["regex"]["commit"], second)

        # a release for another version of the language is said out loud
        manifest = lib / "p8lib.toml"
        manifest.write_text(manifest.read_text() + 'prog8 = "12"\n')
        self.commit(lib)
        self.assertIn(
            "was written for Prog8 (not said), and is now for Prog8 12",
            self.ok("update").stderr,
        )
        self.assertIn("prog8 12", self.ok("list").stdout)
        manifest.write_text(
            manifest.read_text().replace('prog8 = "12"', 'prog8 = "14"')
        )
        third = self.commit(lib)
        self.assertIn(
            "regex was written for Prog8 12, and is now for Prog8 14",
            self.ok("update").stderr,
        )
        self.assertIn("prog8 14", self.ok("list").stdout)
        (lib / "src/regex_evenmore.p8").write_text("regex_evenmore { }\n")
        self.commit(lib)
        self.assertNotIn("written for", self.ok("update").stderr)
        second = self.lock()["regex"]["commit"]
        self.assertNotEqual(second, third)
        newer = self.srcdirs("-target", "c64")[0]
        self.assertNotEqual(newer, clone)
        self.assertTrue((newer / "regex_more.p8").is_file())
        self.assertTrue(clone.is_dir(), "the old commit stays for other projects")

    def test_a_fresh_checkout_installs_what_the_lock_says(self):
        lib = self.library("regex")
        first = self.commit(lib)
        self.program(self.git_dep("regex", lib))
        self.ok("install")
        (lib / "src/regex_more.p8").write_text("regex_more { }\n")
        self.commit(lib)
        shutil.rmtree(self.store)  # another machine
        self.fails("srcdirs", "-target", "c64", expect="'regex' is not installed")
        self.ok("install")
        self.assertEqual(self.lock()["regex"]["commit"], first)
        self.assertFalse((self.srcdirs("-target", "c64")[0] / "regex_more.p8").exists())

    def test_tag_branch_and_rev(self):
        lib = self.library("regex")
        tagged = self.commit(lib, tag="v1.0")
        (lib / "src/regex_more.p8").write_text("regex_more { }\n")
        head = self.commit(lib)
        subprocess.run([*GIT, "-C", str(lib), "branch", "stable", tagged], check=True)
        for ref, commit in (
            ({"tag": "v1.0"}, tagged),
            ({"branch": "stable"}, tagged),
            ({"branch": "main"}, head),
            ({"rev": tagged}, tagged),
            ({}, head),
        ):
            with self.subTest(ref=ref):
                self.program(self.git_dep("regex", lib, **ref))
                self.ok("install")
                self.assertEqual(
                    self.lock()["regex"],
                    {"git": lib.as_uri(), "requested": ref, "commit": commit},
                )
        self.program(self.git_dep("regex", lib, tag="v9"))
        self.fails("install", expect="no tag 'v9'")

    def test_changed_manifest_needs_install(self):
        lib = self.library("regex")
        self.commit(lib, tag="v1.0")
        self.program(self.git_dep("regex", lib))
        self.ok("install")
        self.program(self.git_dep("regex", lib, tag="v1.0"))
        self.fails("srcdirs", "-target", "c64", expect='run "p8lib install"')

    def test_removed_library_leaves_the_lock(self):
        lib = self.library("regex")
        self.commit(lib)
        self.program(self.git_dep("regex", lib))
        self.ok("install")
        self.program("")
        self.ok("install")
        self.assertEqual(self.lock(), {})

    def test_library_of_a_library(self):
        strings2 = self.library("strings2")
        self.commit(strings2)
        regex = self.library(
            "regex", "[dependencies]\n" + self.git_dep("strings2", strings2)
        )
        self.commit(regex)

        self.program(self.git_dep("regex", regex))
        self.fails("install", expect="Only https:// URLs are taken from a library")

        self.program(self.git_dep("regex", regex) + self.git_dep("strings2", strings2))
        self.ok("install")
        self.assertEqual(sorted(self.lock()), ["regex", "strings2"])
        dirs = self.srcdirs("-target", "c64")
        self.assertEqual([d.name for d in dirs], ["src", "src"])
        self.assertTrue(
            (dirs[0] / "regex.p8").is_file() and (dirs[1] / "strings2.p8").is_file()
        )

    def test_two_requests_that_do_not_agree(self):
        strings2 = self.library("strings2")
        self.commit(strings2, tag="v1")
        (strings2 / "src/strings2_more.p8").write_text("strings2_more { }\n")
        self.commit(strings2, tag="v2")
        regex = self.library(
            "regex", "[dependencies]\n" + self.git_dep("strings2", strings2, tag="v1")
        )
        self.commit(regex)

        self.program(
            self.git_dep("regex", regex) + self.git_dep("strings2", strings2, tag="v2")
        )
        result = self.fails("install", expect="'strings2' is wanted in two ways")
        self.assertIn("the program wants", result.stderr)
        self.assertIn("'regex' wants", result.stderr)

        self.program(
            self.git_dep("regex", regex) + self.git_dep("strings2", strings2, tag="v1")
        )
        self.ok("install")

    def test_the_programs_path_stands_for_every_request(self):
        strings2 = self.library("strings2")
        self.commit(strings2)
        regex = self.library(
            "regex", "[dependencies]\n" + self.git_dep("strings2", strings2)
        )
        self.commit(regex)
        self.program(self.git_dep("regex", regex) + self.path_dep("strings2", strings2))
        self.ok("install")
        self.assertEqual(sorted(self.lock()), ["regex"])
        self.assertEqual(self.srcdirs("-target", "c64")[1], strings2 / "src")

    def test_a_library_may_not_use_a_path(self):
        regex = self.library(
            "regex", '[dependencies]\nstrings2 = { path = "../strings2" }\n'
        )
        self.library("strings2")
        self.commit(regex)
        self.program(self.git_dep("regex", regex))
        self.fails("install", expect="only the program's own p8lib.toml may")

    def test_install_a_library_by_name_writes_the_manifest(self):
        regex = self.library("regex", directory="prog8regex")
        self.commit(regex, tag="v1.0")
        strings2 = self.library("strings2")
        self.commit(strings2)
        manifest = self.prog / "p8lib.toml"

        result = self.ok("install", regex.as_uri())  # no manifest yet
        self.assertIn(f'regex = {{ git = "{regex.as_uri()}" }}', result.stderr)
        self.assertEqual(
            manifest.read_text(),
            f'[dependencies]\nregex = {{ git = "{regex.as_uri()}" }}\n',
        )
        self.assertEqual(sorted(self.lock()), ["regex"])
        self.fails("install", regex.as_uri(), expect="'regex' is in")

        manifest.write_text(
            "# my game\n[dependencies]\n# libraries\n"
            f"{self.git_dep('regex', regex)}\n[other]\nkey = 1  # kept\n"
        )
        self.ok("install", strings2.as_uri())
        self.assertEqual(
            manifest.read_text(),
            "# my game\n[dependencies]\n# libraries\n"
            f"{self.git_dep('regex', regex)}"
            f'strings2 = {{ git = "{strings2.as_uri()}" }}\n'
            "\n[other]\nkey = 1  # kept\n",
        )
        self.assertEqual(sorted(self.lock()), ["regex", "strings2"])
        self.assertEqual(len(self.srcdirs("-target", "c64")), 2)

    def test_install_a_library_with_a_tag(self):
        regex = self.library("regex")
        tagged = self.commit(regex, tag="v1.0")
        (regex / "src/regex_more.p8").write_text("regex_more { }\n")
        self.commit(regex)
        self.ok("install", regex.as_uri(), "-tag", "v1.0")
        self.assertIn('tag = "v1.0"', (self.prog / "p8lib.toml").read_text())
        self.assertEqual(self.lock()["regex"]["commit"], tagged)
        self.fails("install", "-tag", "v1.0", expect="go with a library")

    def test_install_a_library_that_cannot_be_used_changes_nothing(self):
        bad = self.library("regex", files={"src/helpers.p8": "helpers { }\n"})
        self.commit(bad)
        plain = self.library("plain")
        (plain / "p8lib.toml").unlink()
        self.commit(plain)
        self.program("# untouched\n")
        before = (self.prog / "p8lib.toml").read_text()
        self.fails("install", bad.as_uri(), expect="src/helpers.p8")
        self.fails("install", plain.as_uri(), expect="not a p8lib library")
        self.fails("install", "not-a-library", expect="not owner/repo and not a URL")
        self.assertEqual((self.prog / "p8lib.toml").read_text(), before)
        self.assertFalse((self.prog / "p8lib.lock").exists())

    def test_install_a_library_into_a_manifest_it_cannot_edit(self):
        regex = self.library("regex")
        self.commit(regex)
        (self.prog / "p8lib.toml").write_text("dependencies = { }\n")
        self.fails("install", regex.as_uri(), expect="add this line by hand")
        self.assertEqual((self.prog / "p8lib.toml").read_text(), "dependencies = { }\n")

    def test_url_that_looks_like_an_option(self):
        self.program('regex = { git = "--upload-pack=touch_pwned" }\n')
        self.fails("install", expect="may not start with '-'")

    def test_repository_without_manifest(self):
        lib = self.library("regex")
        (lib / "p8lib.toml").unlink()
        self.commit(lib)
        self.program(self.git_dep("regex", lib))
        self.fails("install", expect="there is no p8lib.toml")


COMPILERS = [
    c for c in ("prog8c", "prog8c-beta", "prog8c-llvm", "p8c") if shutil.which(c)
]


class Compilers(Case):
    """The whole way: p8lib's answer, given to a real compiler."""

    def compile(self, compiler, target, dirs):
        (self.prog / "main.p8").write_text(
            "%import greet\n%import regex\n"
            "main {\n    sub start() {\n        cx16.r0L = greet.answer() + regex.answer() + regex_platform.id()\n    }\n}\n"
        )
        srcdirs = os.pathsep.join(map(str, dirs))
        options = [] if compiler == "p8c" else ["-plaintext", "-quiet"]
        return subprocess.run(
            [
                compiler,
                "-target",
                target,
                "-check",
                *options,
                "-srcdirs",
                srcdirs,
                "main.p8",
            ],
            cwd=self.prog,
            capture_output=True,
            text=True,
        )

    @unittest.skipUnless(COMPILERS, "no Prog8 compiler on the PATH")
    def test_compilers_find_the_libraries(self):
        greet = self.library("greet")
        self.commit(greet, tag="v1")
        regex = self.library(
            "regex",
            '[targets]\nc64 = ["src/c64"]\n6502 = ["src/6502"]\n',
            {
                "src/regex.p8": "%import regex_platform\nregex {\n    sub answer() -> ubyte { return 42 }\n}\n",
                "src/c64/regex_platform.p8": "regex_platform {\n    sub id() -> ubyte { return 64 }\n}\n",
                "src/6502/regex_platform.p8": "regex_platform {\n    sub id() -> ubyte { return 2 }\n}\n",
            },
        )
        self.program(
            self.git_dep("greet", greet, tag="v1") + self.path_dep("regex", regex)
        )
        self.ok("install")
        for compiler in COMPILERS:
            for target in ("c64", "pet32"):
                with self.subTest(compiler=compiler, target=target):
                    with_libs = self.compile(
                        compiler, target, self.srcdirs("-target", target)
                    )
                    self.assertEqual(
                        with_libs.returncode, 0, with_libs.stdout + with_libs.stderr
                    )
                    without = self.compile(compiler, target, [self.prog])
                    self.assertNotEqual(
                        without.returncode, 0, "the program needs the libraries"
                    )


if __name__ == "__main__":
    unittest.main()
