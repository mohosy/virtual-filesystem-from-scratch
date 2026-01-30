"""CLI entry point for the virtual filesystem.

Provides demo, shell, and bench subcommands.
"""

import sys
import time

from vfs.core.filesystem import FileSystem
from vfs.core.block import BlockDevice, BLOCK_SIZE
from vfs.journal.journal import Journal


BANNER = r"""
 __     _______ ____
 \ \   / /  ___/ ___|
  \ \ / /| |_  \___ \
   \ V / |  _|  ___) |
    \_/  |_|   |____/

  Virtual Filesystem from Scratch
  ext4-inspired · Pure Python
"""


def print_section(title: str) -> None:
    """Print a formatted section header."""
    print(f"\n{'=' * 60}")
    print(f"  {title}")
    print(f"{'=' * 60}\n")


def demo() -> None:
    """Run a non-interactive demo showcasing filesystem capabilities."""
    print(BANNER)

    # Format
    print_section("1. Formatting Filesystem")
    fs = FileSystem()
    fs.format(total_blocks=2048, total_inodes=512)
    fs.mount()
    info = fs.df()
    print(f"  Total blocks : {info['total_blocks']}")
    print(f"  Free blocks  : {info['free_blocks']}")
    print(f"  Total inodes : {info['total_inodes']}")
    print(f"  Free inodes  : {info['free_inodes']}")
    print(f"  Block size   : {info['block_size']} bytes")

    # Create directory tree
    print_section("2. Creating Directory Tree")
    dirs = ["/home", "/home/user", "/home/user/docs", "/home/user/pics",
            "/etc", "/var", "/var/log", "/tmp"]
    for d in dirs:
        fs.mkdir(d)
        print(f"  mkdir {d}")

    # Create files with content
    print_section("3. Creating Files")
    files = {
        "/home/user/docs/hello.txt": b"Hello, Virtual Filesystem!\n",
        "/home/user/docs/notes.md": b"# Notes\n\n- Item 1\n- Item 2\n- Item 3\n",
        "/etc/hostname": b"vfs-host\n",
        "/var/log/syslog": b"[INFO] filesystem mounted successfully\n",
    }
    for path, content in files.items():
        fs.create_file(path)
        fs.write_file(path, content)
        print(f"  created {path} ({len(content)} bytes)")

    # ls -l
    print_section("4. Directory Listing (ls -l /home/user/docs)")
    from vfs.shell.shell import VFSShell
    shell = VFSShell(fs)
    shell._cmd_ls(["-l", "/home/user/docs"])

    # Hard links
    print_section("5. Hard Links")
    fs.link("/home/user/docs/hello.txt", "/home/user/docs/hello_link.txt")
    st1 = fs.stat("/home/user/docs/hello.txt")
    st2 = fs.stat("/home/user/docs/hello_link.txt")
    print(f"  ln /home/user/docs/hello.txt /home/user/docs/hello_link.txt")
    print(f"  hello.txt      inode={st1['inode_number']} links={st1['link_count']}")
    print(f"  hello_link.txt inode={st2['inode_number']} links={st2['link_count']}")

    # Symlinks
    print_section("6. Symbolic Links")
    fs.symlink("/home/user/docs/hello.txt", "/tmp/hello_sym")
    target = fs.readlink("/tmp/hello_sym")
    content = fs.read_file("/tmp/hello_sym")
    print(f"  ln -s /home/user/docs/hello.txt /tmp/hello_sym")
    print(f"  readlink: {target}")
    print(f"  cat: {content.decode()}", end="")

    # Tree
    print_section("7. Tree View")
    shell._cmd_tree(["/"])

    # fsck
    print_section("8. Filesystem Check")
    results = fs.fsck()
    if not results:
        print("  fsck: filesystem is clean")
    else:
        for r in results:
            print(f"  {r}")

    # df
    print_section("9. Disk Usage (df)")
    shell._cmd_df([])

    # Large file with indirect blocks
    print_section("10. Large File (Indirect Block Addressing)")
    large_data = b"X" * (BLOCK_SIZE * 15)  # 15 blocks = needs indirect
    fs.create_file("/home/user/bigfile.bin")
    fs.write_file("/home/user/bigfile.bin", large_data)
    st = fs.stat("/home/user/bigfile.bin")
    print(f"  Created /home/user/bigfile.bin")
    print(f"  Size: {st['size']} bytes ({st['size'] // BLOCK_SIZE} blocks)")
    read_back = fs.read_file("/home/user/bigfile.bin")
    print(f"  Read back: {len(read_back)} bytes, match={read_back == large_data}")

    # Journal demo
    print_section("11. Journal / Write-Ahead Log")
    device = BlockDevice(128)
    journal = Journal(device)

    # Committed transaction
    txn1 = journal.begin_transaction()
    old = device.read_block(64)
    journal.log_write(txn1, 64, old, b"committed-data")
    journal.commit(txn1)
    print(f"  Transaction {txn1}: committed (wrote to block 64)")

    # Aborted transaction
    txn2 = journal.begin_transaction()
    old2 = device.read_block(65)
    device.write_block(65, b"should-be-undone")
    journal.log_write(txn2, 65, old2, b"should-be-undone")
    journal.abort(txn2)
    after_abort = device.read_block(65)
    print(f"  Transaction {txn2}: aborted (block 65 restored={after_abort == old2})")

    # Replay
    actions = journal.replay()
    print(f"  Journal replay: {len(actions)} actions")
    for a in actions:
        print(f"    {a}")

    fs.umount()
    print_section("Demo Complete")
    print("  All operations completed successfully!\n")


def shell_mode() -> None:
    """Launch the interactive shell."""
    print(BANNER)
    fs = FileSystem()
    fs.format(total_blocks=2048, total_inodes=512)
    fs.mount()
    from vfs.shell.shell import VFSShell
    sh = VFSShell(fs)
    sh.run()
    fs.umount()


def bench(n: int = 500) -> None:
    """Run performance benchmarks."""
    print(BANNER)
    print_section(f"Performance Benchmark (n={n})")

    fs = FileSystem()
    fs.format(total_blocks=8192, total_inodes=2048)
    fs.mount()

    # File creation
    t0 = time.perf_counter()
    for i in range(n):
        fs.create_file(f"/file_{i:04d}.txt")
    t1 = time.perf_counter()
    create_rate = n / (t1 - t0)
    print(f"  File creation : {create_rate:,.0f} ops/sec ({n} files in {t1-t0:.3f}s)")

    # Write
    data = b"benchmark data payload\n" * 10
    t0 = time.perf_counter()
    for i in range(n):
        fs.write_file(f"/file_{i:04d}.txt", data)
    t1 = time.perf_counter()
    write_rate = n / (t1 - t0)
    print(f"  File write    : {write_rate:,.0f} ops/sec ({n} files in {t1-t0:.3f}s)")

    # Read
    t0 = time.perf_counter()
    for i in range(n):
        fs.read_file(f"/file_{i:04d}.txt")
    t1 = time.perf_counter()
    read_rate = n / (t1 - t0)
    print(f"  File read     : {read_rate:,.0f} ops/sec ({n} files in {t1-t0:.3f}s)")

    # Stat
    t0 = time.perf_counter()
    for i in range(n):
        fs.stat(f"/file_{i:04d}.txt")
    t1 = time.perf_counter()
    stat_rate = n / (t1 - t0)
    print(f"  File stat     : {stat_rate:,.0f} ops/sec ({n} files in {t1-t0:.3f}s)")

    # Cleanup
    t0 = time.perf_counter()
    for i in range(n):
        fs.unlink(f"/file_{i:04d}.txt")
    t1 = time.perf_counter()
    del_rate = n / (t1 - t0)
    print(f"  File delete   : {del_rate:,.0f} ops/sec ({n} files in {t1-t0:.3f}s)")

    fs.umount()
    print()


def main() -> None:
    """CLI entry point."""
    if len(sys.argv) < 2:
        print("Usage: python main.py <demo|shell|bench>")
        print("  demo   Run non-interactive demonstration")
        print("  shell  Launch interactive POSIX shell")
        print("  bench  Run performance benchmarks")
        sys.exit(1)

    cmd = sys.argv[1]
    if cmd == "demo":
        demo()
    elif cmd == "shell":
        shell_mode()
    elif cmd == "bench":
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 500
        bench(n)
    else:
        print(f"Unknown command: {cmd}")
        sys.exit(1)


if __name__ == "__main__":
    main()
