# Virtual Filesystem from Scratch

![Python](https://img.shields.io/badge/Python-3.10+-blue?logo=python&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)
![Tests](https://img.shields.io/badge/Tests-passing-brightgreen)

An **ext4-inspired virtual filesystem** implemented entirely in pure Python. Features inodes, block allocation bitmaps, directory trees, write-ahead journaling, hard/soft links, and an interactive POSIX shell.

## Features

- **Block Device Layer** — simulated fixed-size block storage with I/O counters
- **Inode-based metadata** — file type, permissions, timestamps, link count, direct + indirect block pointers
- **Block Allocation Bitmap** — O(1) amortized allocation with next-free hint
- **Directory Entries** — serialized name-to-inode mappings with type tags
- **Hard Links & Symbolic Links** — with loop detection (max 40 follows)
- **Write-Ahead Journal (WAL)** — ring-buffer journal with begin/commit/abort, redo and undo recovery
- **POSIX Shell** — 20+ commands: `ls`, `cd`, `mkdir`, `cat`, `echo`, `ln`, `tree`, `stat`, `df`, `fsck`, `hexdump`, `chmod`, and more
- **Filesystem Check (fsck)** — validates structural integrity
- **Indirect Block Addressing** — supports files larger than 12 blocks via single and double indirect pointers
- **Performance Benchmarks** — measures create/read/write/stat/delete ops/sec

## Architecture

```
┌─────────────────────────────────────────────────┐
│                  POSIX Shell                     │
│  ls  cd  mkdir  cat  echo  ln  tree  stat  ...  │
├─────────────────────────────────────────────────┤
│              File System Layer                   │
│  path resolution · file ops · dir ops · links   │
├──────────────────────┬──────────────────────────┤
│   Inode Manager      │    Journal (WAL)         │
│   inode table        │    txn begin/commit      │
│   direct+indirect    │    crash recovery        │
├──────────────────────┼──────────────────────────┤
│   Directory Layer    │    Block Bitmap          │
│   dir entries        │    allocation tracking   │
├──────────────────────┴──────────────────────────┤
│              Block Device Layer                  │
│         4 KB blocks · read/write/zero            │
└─────────────────────────────────────────────────┘
```

## Data Structures

| Structure | Description |
|-----------|-------------|
| **Superblock** | Magic number, block/inode counts, mount state, timestamps |
| **Inode** | 256-byte records with 12 direct + single/double indirect block pointers |
| **Bitmap** | Bit-level allocation tracking with next-free hint for O(1) sequential alloc |
| **Directory** | Variable-length serialized entries: `[name_len][name][inode_num][type]` |
| **Journal** | Ring-buffer of before/after images with commit/abort records |

## Technical Highlights

- **Block size**: 4,096 bytes (matching ext4 default)
- **Inode size**: 256 bytes (matching ext4)
- **Max direct blocks**: 12 per inode
- **Indirect addressing**: single indirect (1,024 pointers) + double indirect (1,048,576 pointers)
- **Bitmap allocation**: O(1) amortized with hint, O(n) worst case scan
- **Path resolution**: O(d) where d = depth, with symlink loop detection
- **Journal**: 32-block ring buffer with redo/undo crash recovery
- **All serialization**: via Python `struct` module for exact binary layout

## Usage

```bash
# Run the demo
python main.py demo

# Launch interactive shell
python main.py shell

# Run performance benchmarks
python main.py bench

# Run tests
python -m pytest tests/ -v
```

## Demo Output

```
 __     _______ ____
 \ \   / /  ___/ ___|
  \ \ / /| |_  \___ \
   \ V / |  _|  ___) |
    \_/  |_|   |____/

  Virtual Filesystem from Scratch
  ext4-inspired · Pure Python

============================================================
  1. Formatting Filesystem
============================================================

  Total blocks : 2048
  Free blocks  : 2031
  Total inodes : 512
  Free inodes  : 510

============================================================
  2. Creating Directory Tree
============================================================

  mkdir /home
  mkdir /home/user
  mkdir /home/user/docs
  ...

============================================================
  7. Tree View
============================================================

/
├── home
│   └── user
│       ├── docs
│       │   ├── hello.txt
│       │   ├── notes.md
│       │   └── hello_link.txt
│       └── pics
├── etc
│   └── hostname
├── var
│   └── log
│       └── syslog
└── tmp
    └── hello_sym -> /home/user/docs/hello.txt
```

## Shell Example

```
vfs:/$ mkdir /projects
vfs:/$ echo "Hello VFS" > /projects/readme.txt
vfs:/$ cat /projects/readme.txt
Hello VFS
vfs:/$ ls -l /projects
-rw-r--r--   1        9 Jan 29 12:00 readme.txt
vfs:/$ stat /projects/readme.txt
  File: /projects/readme.txt
  Size: 9	Type: regular
 Inode: 3	Links: 1
 Perms: rw-r--r-- (0o644)
vfs:/$ tree /
/
└── projects
    └── readme.txt
```

## Author

**Mo Shirmohammadi**

## License

MIT
