# ClassJudge

**A self-hosted coding classroom for macOS.** Run it on the teacher's Mac. Students open a web page on the same network, read problems, write code in a real editor, and submit. Their code is compiled, run against your test cases in a sandbox, and graded on the spot. You watch submissions arrive live, read every student's code, and export the scoreboard.

AI assistants on the teacher's Mac (Claude Code, Claude Desktop, Cursor, VS Code, …) can also connect through a built-in **MCP server** to write problems, generate test data from a reference solution, check it, and publish it.

| | |
|---|---|
| **Languages** | Python 3 · Java 17 (older LTS) · Java 25 · C++17 · newest C++ (C++26 on current Xcode, otherwise C++23) |
| **Editor** | [Monaco](https://github.com/microsoft/monaco-editor), the open-source editor behind VS Code, with syntax highlighting, autocomplete, and multi-cursor |
| **Statements** | Markdown + LaTeX math ([marked](https://github.com/markedjs/marked), [DOMPurify](https://github.com/cure53/DOMPurify), [KaTeX](https://katex.org)) |
| **Server** | Python standard library only, no `pip install`. HTTPS, SQLite, macOS `sandbox-exec` |
| **Requirements** | macOS 11+ with Apple's Command Line Tools (gives Python 3 and clang). A JDK for Java |

---

## Download (Mac app)

Get **ClassJudge-x.y.z.dmg** from the [Releases page](https://github.com/orangetheorange/CodeChef/releases/latest). It runs on Apple silicon and Intel Macs, macOS 12 or newer.

1. Open the DMG and drag **ClassJudge** into **Applications**.
2. The first time, **right-click ClassJudge → Open → Open**. The app is not notarized by Apple, so a normal double-click is blocked once. If macOS says the app is damaged, run `xattr -dr com.apple.quarantine /Applications/ClassJudge.app`.
3. If asked, install Apple's **Command Line Tools**. They provide Python 3 and the C++ compiler that grade students' code.

The app starts the server for you and has two tabs:

* **Server:** start/stop, port, HTTPS on/off, the addresses students should open (click to copy), and the server log.
* **Teacher Dashboard:** the full teacher dashboard inside the app. You can also open it in your browser.

Quitting the app stops the server. Data is kept in `~/Library/Application Support/ClassJudge`.

## Run from source

```bash
git clone https://github.com/orangetheorange/CodeChef.git
cd CodeChef
./start.command            # or double-click start.command in Finder
```

The first start:

1. offers to install the **Command Line Tools** if they are missing (`xcode-select --install`),
2. downloads the open-source editor libraries once (about 20 MB) into `web/vendor/`, so later classes work offline,
3. detects your compilers and JDKs,
4. creates a self-signed HTTPS certificate and opens **https://localhost:8443/admin**, where you choose a teacher password.

The terminal and the **Live** page show the address students should open, for example `https://Teachers-MacBook.local:8443/`.

> **Certificate warning.** The certificate is self-signed, so each student's browser warns once. They click **Advanced → Proceed** (Chrome/Edge) or **Show Details → visit this website** (Safari). To avoid this, put your own certificate in `data/cert.pem` and `data/key.pem`, or run with `--http` on a trusted network.

**Java:** install a JDK 25, for example [Eclipse Temurin](https://adoptium.net). If no JDK 17 is installed, "Java 17" uses JDK 25 with `javac --release 17`, which enforces the Java 17 language and API. Install Temurin 17 as well to run it on a real Java 17 VM.


### Command-line options

```
./start.command --port 9443        # change port (remembered)
./start.command --http             # plain HTTP instead of HTTPS (remembered; --https to switch back)
./start.command --no-browser       # don't open the dashboard
./start.command --reset-password   # forgot the teacher password
./start.command --data ~/ClassJudgeData   # keep data somewhere else
```

---

## For students

* Open the address from your teacher and **join** with your name and a PIN you choose. Use the same name and PIN on any computer to get your work back. The teacher can reset a forgotten PIN.
* Choose a problem. The statement, limits, and examples are on the left; the editor is on the right.
* **Run** (⌘/Ctrl+Enter) runs your code on the input box. Choosing a sample fills the box with that sample's input, and you see whether your output matches.
* **Submit** (⌘/Ctrl+Shift+Enter) grades your code against all tests. You see the verdict, your score, and the details of each sample test.
* Your code is saved in the browser for each problem and language. **My submissions** lets you load any earlier version.

Verdicts: **AC** Accepted · **WA** Wrong Answer · **TLE** Time Limit Exceeded · **MLE** Memory Limit Exceeded · **RE** Runtime Error · **CE** Compilation Error · **OLE** Output Limit Exceeded.

## For teachers

* **Live**: every submission as it happens, with filters by problem or student. Click a row to see the code, compiler output, and each test's input, expected output, and actual output. You can rejudge or delete it.
* **Problems**: create, edit, reorder, publish or hide, import or export (JSON). The editor has:
  * a Markdown statement with live preview and `$math$`,
  * test cases: **sample** tests are shown to students, the others are hidden. Each test has points, which gives partial scores,
  * a **reference solution**: fill empty expected outputs, regenerate them all, or *test against all tests* to check your data,
  * optional **starter code** per language and a list of allowed languages,
  * output checking: ignore whitespace (default), line by line, exact, case-insensitive, or numbers with a tolerance,
  * time and memory limits. Each language's time limit is multiplied by a factor set in **Settings**: Python ×2 and Java ×1.5 by default.
* **Students**: who joined, who is online, PIN reset, remove a student.
* **Scoreboard**: best score per student and problem. Click a cell to see those submissions. Download as CSV.
* **Settings**: class code (required to join), close new joins, whether hidden-test verdicts are shown, time multipliers, password, the **AI tools (MCP)** switch, and **Stop server**.

Three example problems (A + B, Reverse the Words, Counting Primes) are added on first start. They stay hidden until you publish them.

---

## AI problem authoring (MCP)

Turn on **Settings → AI tools (MCP)**. ClassJudge then serves the [Model Context Protocol](https://modelcontextprotocol.io) at `http://127.0.0.1:8765/mcp`. It accepts connections from this Mac only, and every request needs a bearer token. The Settings page shows ready-to-copy configurations.

**Claude Code**

```bash
claude mcp add --transport http classjudge http://127.0.0.1:8765/mcp --header "Authorization: Bearer <token>"
```

**Claude Desktop** and other clients that only start local commands use the stdio bridge. It reads the port and token from `data/config.json`:

```json
{ "mcpServers": { "classjudge": { "command": "/usr/bin/python3", "args": ["/path/to/classjudge/mcp_stdio.py"] } } }
```

**Tools:** `list_problems`, `get_problem`, `create_problem`, `update_problem`, `add_tests`, `delete_problem`, `set_published`, `test_solution`, `run_code`, `list_submissions`, `get_submission`, `get_scoreboard`, `list_languages`, `problem_format`.

When a problem is created with a `reference_solution`, ClassJudge **runs that code** to produce the expected outputs, so the AI writes only the inputs. `test_solution` then checks that correct code is accepted and wrong code fails. Example prompt:

> Create a ClassJudge problem for beginners about checking whether a word is a palindrome. Give 2 samples and 10 hidden tests including edge cases, use a Python reference solution to generate the outputs, then test a C++ solution against it. Leave it unpublished.

## Problem JSON format

Used by import/export and MCP:

```json
{
  "format": "classjudge-problems", "version": 1,
  "problems": [{
    "id": "a-plus-b",
    "title": "A + B",
    "statement": "Read two integers $a$ and $b$ ...",
    "difficulty": "Easy",
    "tags": ["warm-up"],
    "time_limit_ms": 1000,
    "memory_limit_mb": 256,
    "languages": [],
    "starter_code": { "python3": "a, b = map(int, input().split())\n" },
    "checker": "tokens",
    "published": false,
    "tests": [
      { "input": "2 3\n", "output": "5\n", "is_sample": true, "points": 1, "explanation": "$2+3=5$" },
      { "input": "1000000000 1000000000\n", "output": "2000000000\n", "is_sample": false, "points": 1 }
    ]
  }]
}
```

Language ids are `python3`, `java_old`, `java_new`, `cpp17` and `cpp_new`. Checkers are `tokens`, `lines`, `exact`, `tokens_ci`, and `float:<tolerance>`.

---

## Security model

ClassJudge is for a classroom on a trusted network, not for hostile users on the internet.

* All student code runs under macOS **`sandbox-exec`**:
  * network access is blocked,
  * `fork`/subprocesses are blocked at run time,
  * writes are allowed only in a fresh temporary folder,
  * **reads of your home folder and the ClassJudge data folder are blocked**, so students can't read hidden tests or your files.
* The judge stops a program when it exceeds the CPU-time or output-size limit (`ulimit`), the wall-clock limit, or the resident-memory limit.
* The teacher dashboard needs a password, and the first setup works only from the Mac itself. Students sign in with a name and a PIN (hashed). JSON-only APIs block cross-site form posts.
* The MCP endpoint accepts connections from 127.0.0.1 only, requires a random token, and rejects foreign `Origin` headers.

Apple marks `sandbox-exec` as deprecated, but it works on current macOS and is used by many tools. If you need stronger isolation, run ClassJudge under a separate macOS user account.

## Configuration

`data/config.json` holds all settings. Most can be changed in the dashboard. Advanced toolchain overrides:

```json
"languages": {
  "python3":  { "path": "/opt/homebrew/bin/python3.13" },
  "java_old": { "jdk_home": "/Library/Java/JavaVirtualMachines/temurin-17.jdk/Contents/Home", "release": 17 },
  "java_new": { "jdk_home": "/Library/Java/JavaVirtualMachines/temurin-25.jdk/Contents/Home" },
  "cpp17":    { "compiler": "/opt/homebrew/bin/g++-15" },
  "cpp_new":  { "compiler": "/usr/bin/clang++", "std": "c++23" }
},
"workers": 4
```

To make "older Java" target Java 11 instead, set `"java_old": {"release": 11}`. ClassJudge uses the newest Python 3 it finds (Homebrew, python.org, or the system one). It includes a `<bits/stdc++.h>` for clang users. Restart after editing.

## Development

```bash
/usr/bin/python3 tests/smoke_test.py   # starts a server on a temp folder and tests every language, the APIs and MCP
```

Build the Mac app, DMG and zip into `dist/`. The app is universal (arm64 + x86_64) and needs only the Command Line Tools:

```bash
scripts/build_release.sh                       # ad-hoc signed
SIGN_IDENTITY="Developer ID Application: …" scripts/build_release.sh   # with your own certificate
```

Layout:

```
classjudge/      server (stdlib only): __main__ (startup), server (HTTP API), judge (sandbox + grading),
                 problems (CRUD), mcp (MCP server), db (SQLite), config, vendor (front-end libraries)
web/             student app (index.html, student.js), teacher app (admin.html, admin.js), shared common.js
include/bits/    stdc++.h shim for clang
macos/           native app (AppKit + WKWebView) that runs the bundled server, and its icon
scripts/         build_release.sh: .app, .dmg and .zip
mcp_stdio.py     stdio-to-HTTP MCP bridge
examples/        example problem pack
```

## License

MIT. Monaco Editor, marked, DOMPurify, and KaTeX are downloaded from npm at first start and keep their own (MIT / Apache-2.0) licenses.
