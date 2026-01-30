"""Interactive POSIX-like shell for the virtual filesystem."""

import shlex
import time
from datetime import datetime
from typing import List

from ..core.filesystem import FileSystem
from ..core.inode import InodeType


class VFSShell:
    """Interactive shell for the virtual filesystem."""

    def __init__(self, fs: FileSystem) -> None:
        self.fs: FileSystem = fs
        self.cwd: str = "/"
        self.running: bool = True

    def _resolve_path(self, path: str) -> str:
        """Resolve a path relative to cwd into an absolute path."""
        if not path:
            return self.cwd
        if path.startswith("/"):
            parts = path.split("/")
        else:
            parts = (self.cwd.rstrip("/") + "/" + path).split("/")
        resolved: List[str] = []
        for p in parts:
            if p == "" or p == ".":
                continue
            elif p == "..":
                if resolved:
                    resolved.pop()
            else:
                resolved.append(p)
        return "/" + "/".join(resolved)

    def run(self) -> None:
        """Start the interactive REPL loop."""
        print("Virtual Filesystem Shell. Type 'help' for commands.")
        while self.running:
            try:
                line = input(f"vfs:{self.cwd}$ ")
            except (EOFError, KeyboardInterrupt):
                print()
                break
            line = line.strip()
            if not line:
                continue
            self._execute(line)

    def _execute(self, line: str) -> None:
        if line.startswith("echo ") and (">>" in line or ">" in line):
            self._cmd_echo_redirect(line)
            return
        try:
            tokens = shlex.split(line)
        except ValueError as e:
            print(f"Parse error: {e}")
            return
        if not tokens:
            return
        cmd = tokens[0]
        args = tokens[1:]
        commands = {
            "ls": self._cmd_ls, "cd": self._cmd_cd, "pwd": self._cmd_pwd,
            "mkdir": self._cmd_mkdir, "rmdir": self._cmd_rmdir,
            "touch": self._cmd_touch, "cat": self._cmd_cat,
            "rm": self._cmd_rm, "cp": self._cmd_cp, "mv": self._cmd_mv,
            "ln": self._cmd_ln, "readlink": self._cmd_readlink,
            "stat": self._cmd_stat, "df": self._cmd_df, "fsck": self._cmd_fsck,
            "tree": self._cmd_tree, "hexdump": self._cmd_hexdump,
            "chmod": self._cmd_chmod, "help": self._cmd_help,
            "exit": self._cmd_exit, "quit": self._cmd_exit,
        }
        handler = commands.get(cmd)
        if handler:
            try:
                handler(args)
            except Exception as e:
                print(f"Error: {e}")
        else:
            print(f"Unknown command: {cmd}. Type 'help' for available commands.")

    def _cmd_ls(self, args: List[str]) -> None:
        long_format = False
        path = self.cwd
        for a in args:
            if a == "-l":
                long_format = True
            else:
                path = self._resolve_path(a)
        entries = self.fs.listdir(path)
        if not long_format:
            for entry in entries:
                print(entry.name)
            return
        for entry in entries:
            try:
                entry_path = path.rstrip("/") + "/" + entry.name
                if entry_path == "//":
                    entry_path = "/"
                st = self.fs.stat(entry_path)
                type_char = {"REGULAR": "-", "DIRECTORY": "d", "SYMLINK": "l"}.get(
                    st["type"], "?"
                )
                perms = st["permissions"]
                links = st["link_count"]
                size = st["size"]
                mtime = datetime.fromtimestamp(st["modified_at"]).strftime("%b %d %H:%M")
                name = entry.name
                if st["type"] == "SYMLINK":
                    try:
                        target = self.fs.readlink(entry_path)
                        name = f"{name} -> {target}"
                    except Exception:
                        pass
                print(f"{type_char}{perms} {links:3d} {size:8d} {mtime} {name}")
            except Exception:
                print(f"  {entry.name}")

    def _cmd_cd(self, args: List[str]) -> None:
        if not args:
            self.cwd = "/"
            return
        path = self._resolve_path(args[0])
        st = self.fs.stat(path)
        if st["type"] != "DIRECTORY":
            print(f"cd: {args[0]}: Not a directory")
            return
        self.cwd = path

    def _cmd_pwd(self, args: List[str]) -> None:
        print(self.cwd)

    def _cmd_mkdir(self, args: List[str]) -> None:
        if not args:
            print("mkdir: missing operand")
            return
        self.fs.mkdir(self._resolve_path(args[0]))

    def _cmd_rmdir(self, args: List[str]) -> None:
        if not args:
            print("rmdir: missing operand")
            return
        self.fs.rmdir(self._resolve_path(args[0]))

    def _cmd_touch(self, args: List[str]) -> None:
        if not args:
            print("touch: missing operand")
            return
        path = self._resolve_path(args[0])
        try:
            self.fs.stat(path)
        except FileNotFoundError:
            self.fs.create_file(path)

    def _cmd_cat(self, args: List[str]) -> None:
        if not args:
            print("cat: missing operand")
            return
        data = self.fs.read_file(self._resolve_path(args[0]))
        text = data.decode("utf-8", errors="replace")
        print(text, end="")
        if text and not text.endswith("\n"):
            print()

    def _cmd_echo_redirect(self, line: str) -> None:
        append = ">>" in line
        if append:
            parts = line.split(">>", 1)
        else:
            parts = line.split(">", 1)
        text = parts[0].replace("echo ", "", 1).strip()
        if (text.startswith('"') and text.endswith('"')) or (
            text.startswith("'") and text.endswith("'")):
            text = text[1:-1]
        filepath = parts[1].strip()
        path = self._resolve_path(filepath)
        if append:
            try:
                existing = self.fs.read_file(path)
            except FileNotFoundError:
                existing = b""
                self.fs.create_file(path)
            self.fs.write_file(path, existing + text.encode("utf-8"))
        else:
            try:
                self.fs.stat(path)
            except FileNotFoundError:
                self.fs.create_file(path)
            self.fs.write_file(path, text.encode("utf-8"))

    def _cmd_rm(self, args: List[str]) -> None:
        if not args:
            print("rm: missing operand")
            return
        self.fs.unlink(self._resolve_path(args[0]))

    def _cmd_cp(self, args: List[str]) -> None:
        if len(args) < 2:
            print("cp: missing operand")
            return
        src = self._resolve_path(args[0])
        dst = self._resolve_path(args[1])
        data = self.fs.read_file(src)
        try:
            self.fs.stat(dst)
        except FileNotFoundError:
            self.fs.create_file(dst)
        self.fs.write_file(dst, data)

    def _cmd_mv(self, args: List[str]) -> None:
        if len(args) < 2:
            print("mv: missing operand")
            return
        self.fs.rename(self._resolve_path(args[0]), self._resolve_path(args[1]))

    def _cmd_ln(self, args: List[str]) -> None:
        if not args:
            print("ln: missing operand")
            return
        if args[0] == "-s":
            if len(args) < 3:
                print("ln: missing operand")
                return
            self.fs.symlink(args[1], self._resolve_path(args[2]))
        else:
            if len(args) < 2:
                print("ln: missing operand")
                return
            self.fs.link(self._resolve_path(args[0]), self._resolve_path(args[1]))

    def _cmd_readlink(self, args: List[str]) -> None:
        if not args:
            print("readlink: missing operand")
            return
        print(self.fs.readlink(self._resolve_path(args[0])))

    def _cmd_stat(self, args: List[str]) -> None:
        if not args:
            print("stat: missing operand")
            return
        path = self._resolve_path(args[0])
        st = self.fs.stat(path)
        print(f"  File: {path}")
        print(f"  Size: {st['size']}\tType: {st['type'].lower()}")
        print(f" Inode: {st['inode_number']}\tLinks: {st['link_count']}")
        perms_oct = oct(st['permissions_octal'])
        print(f" Perms: {st['permissions']} ({perms_oct})")
        print(f"Access: {datetime.fromtimestamp(st['accessed_at'])}")
        print(f"Modify: {datetime.fromtimestamp(st['modified_at'])}")
        print(f" Birth: {datetime.fromtimestamp(st['created_at'])}")

    def _cmd_df(self, args: List[str]) -> None:
        info = self.fs.df()
        print(f"{'Filesystem':<12} {'Blocks':>8} {'Used':>8} {'Free':>8} {'Use%':>6}")
        total = info["total_blocks"]
        used = info["used_blocks"]
        free = info["free_blocks"]
        pct = (used / total * 100) if total > 0 else 0
        print(f"{'vfs':<12} {total:>8} {used:>8} {free:>8} {pct:>5.1f}%")
        print()
        total_i = info["total_inodes"]
        used_i = info["used_inodes"]
        free_i = info["free_inodes"]
        pct_i = (used_i / total_i * 100) if total_i > 0 else 0
        print(f"{'Inodes':<12} {total_i:>8} {used_i:>8} {free_i:>8} {pct_i:>5.1f}%")

    def _cmd_fsck(self, args: List[str]) -> None:
        results = self.fs.fsck()
        if not results:
            print("fsck: filesystem is clean")
        else:
            for msg in results:
                print(f"fsck: {msg}")

    def _cmd_tree(self, args: List[str]) -> None:
        path = self._resolve_path(args[0]) if args else self.cwd
        print(path)
        self._print_tree(path, "")

    def _print_tree(self, path: str, prefix: str) -> None:
        try:
            entries = self.fs.listdir(path)
        except Exception:
            return
        entries = [e for e in entries if e.name not in (".", "..")]
        for i, entry in enumerate(entries):
            is_last = i == len(entries) - 1
            connector = "\u2514\u2500\u2500 " if is_last else "\u251c\u2500\u2500 "
            name = entry.name
            # Check if symlink
            entry_path = path.rstrip("/") + "/" + entry.name
            try:
                st = self.fs.stat(entry_path)
                if st["type"] == "SYMLINK":
                    try:
                        target = self.fs.readlink(entry_path)
                        name = f"{name} -> {target}"
                    except Exception:
                        pass
            except Exception:
                pass
            print(f"{prefix}{connector}{name}")
            if entry.entry_type == InodeType.DIRECTORY:
                extension = "    " if is_last else "\u2502   "
                child_path = entry_path
                self._print_tree(child_path, prefix + extension)

    def _cmd_hexdump(self, args: List[str]) -> None:
        if not args:
            print("hexdump: missing operand")
            return
        data = self.fs.read_file(self._resolve_path(args[0]))
        for offset in range(0, len(data), 16):
            chunk = data[offset:offset + 16]
            hex_part = " ".join(f"{b:02x}" for b in chunk)
            ascii_part = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
            print(f"{offset:08x}  {hex_part:<48s}  |{ascii_part}|")

    def _cmd_chmod(self, args: List[str]) -> None:
        if len(args) < 2:
            print("chmod: missing operand")
            return
        try:
            mode = int(args[0], 8)
        except ValueError:
            print(f"chmod: invalid mode: {args[0]}")
            return
        path = self._resolve_path(args[1])
        st = self.fs.stat(path)
        inode_num = st["inode_number"]
        from ..core.inode import Permissions
        self.fs._inodes[inode_num].permissions = Permissions.from_octal(mode)

    def _cmd_help(self, args: List[str]) -> None:
        cmds = [
            ("ls [-l] [path]", "List directory contents"),
            ("cd <path>", "Change directory"),
            ("pwd", "Print working directory"),
            ("mkdir <path>", "Create directory"),
            ("rmdir <path>", "Remove empty directory"),
            ("touch <path>", "Create empty file"),
            ("cat <path>", "Read file contents"),
            ("echo <text> > <path>", "Write text to file"),
            ("echo <text> >> <path>", "Append text to file"),
            ("rm <path>", "Remove file"),
            ("cp <src> <dst>", "Copy file"),
            ("mv <src> <dst>", "Rename/move file"),
            ("ln <target> <link>", "Create hard link"),
            ("ln -s <target> <link>", "Create symbolic link"),
            ("readlink <path>", "Show symlink target"),
            ("stat <path>", "Show detailed inode info"),
            ("df", "Show disk usage"),
            ("fsck", "Run filesystem check"),
            ("tree [path]", "Recursive tree view"),
            ("hexdump <path>", "Hex dump of file"),
            ("chmod <mode> <path>", "Change permissions (octal)"),
            ("help", "Show this help"),
            ("exit / quit", "Exit shell"),
        ]
        print("\nAvailable commands:")
        for cmd, desc in cmds:
            print(f"  {cmd:<28s} {desc}")
        print()

    def _cmd_exit(self, args: List[str]) -> None:
        self.running = False
