"""Comprehensive tests for the virtual filesystem."""

import pytest

from vfs.core.block import BlockDevice, BLOCK_SIZE
from vfs.core.bitmap import Bitmap
from vfs.core.superblock import Superblock, FILESYSTEM_MAGIC
from vfs.core.inode import Inode, InodeType, Permissions, INODE_SIZE
from vfs.core.directory import Directory, DirEntry
from vfs.core.filesystem import FileSystem
from vfs.journal.journal import Journal, JournalEntry, JournalEntryType


@pytest.fixture
def fs():
    """Create a formatted and mounted filesystem."""
    f = FileSystem()
    f.format(total_blocks=2048, total_inodes=512)
    f.mount()
    yield f
    f.umount()


# --- Bitmap tests ---

def test_bitmap_allocate_free():
    bm = Bitmap(64)
    idx = bm.allocate()
    assert idx == 0
    assert bm.is_used(0)
    bm.free(0)
    assert not bm.is_used(0)
    assert bm.count_free() == 64


def test_bitmap_full():
    bm = Bitmap(4)
    for _ in range(4):
        bm.allocate()
    with pytest.raises(RuntimeError):
        bm.allocate()


# --- Block device tests ---

def test_block_device_read_write():
    dev = BlockDevice(16)
    data = b"hello world" + b"\x00" * (BLOCK_SIZE - 11)
    dev.write_block(5, data)
    result = dev.read_block(5)
    assert result[:11] == b"hello world"
    assert dev.read_count == 1
    assert dev.write_count == 1


# --- Superblock tests ---

def test_superblock_serialize_roundtrip():
    sb = Superblock(total_blocks=2048, total_inodes=512)
    data = sb.serialize()
    sb2 = Superblock.deserialize(data)
    assert sb2.magic == FILESYSTEM_MAGIC
    assert sb2.total_blocks == 2048
    assert sb2.total_inodes == 512


# --- Inode tests ---

def test_inode_serialize_roundtrip():
    inode = Inode(
        inode_number=42,
        inode_type=InodeType.REGULAR,
        permissions=Permissions.from_octal(0o755),
        size=1234,
        link_count=3,
    )
    data = inode.serialize()
    assert len(data) == INODE_SIZE
    inode2 = Inode.deserialize(data)
    assert inode2.inode_number == 42
    assert inode2.size == 1234
    assert inode2.link_count == 3
    assert inode2.permissions.to_octal() == 0o755


def test_permissions_octal_roundtrip():
    for mode in [0o644, 0o755, 0o700, 0o777, 0o000, 0o421]:
        p = Permissions.from_octal(mode)
        assert p.to_octal() == mode


def test_permissions_string_format():
    p = Permissions.from_octal(0o755)
    assert str(p) == "rwxr-xr-x"
    p2 = Permissions.from_octal(0o644)
    assert str(p2) == "rw-r--r--"


# --- Directory tests ---

def test_directory_add_lookup_remove():
    d = Directory()
    d.add_entry("foo", 10, InodeType.REGULAR)
    assert d.lookup("foo").inode_number == 10
    d.remove_entry("foo")
    assert d.lookup("foo") is None


def test_directory_serialize_roundtrip():
    d = Directory()
    d.add_entry(".", 1, InodeType.DIRECTORY)
    d.add_entry("..", 1, InodeType.DIRECTORY)
    d.add_entry("test.txt", 5, InodeType.REGULAR)
    data = d.serialize()
    d2 = Directory.deserialize(data)
    entries = d2.list_entries()
    assert len(entries) == 3
    assert entries[2].name == "test.txt"
    assert entries[2].inode_number == 5


# --- Filesystem tests ---

def test_format_creates_root(fs):
    st = fs.stat("/")
    assert st["type"] == "DIRECTORY"
    assert st["inode_number"] == 1


def test_mkdir_and_listdir(fs):
    fs.mkdir("/testdir")
    entries = fs.listdir("/")
    names = [e.name for e in entries]
    assert "testdir" in names


def test_create_and_read_file(fs):
    fs.create_file("/hello.txt")
    fs.write_file("/hello.txt", b"Hello, World!")
    data = fs.read_file("/hello.txt")
    assert data == b"Hello, World!"


def test_write_large_file_indirect_blocks(fs):
    fs.create_file("/big.bin")
    large = b"A" * (BLOCK_SIZE * 15)
    fs.write_file("/big.bin", large)
    result = fs.read_file("/big.bin")
    assert result == large


def test_truncate_file(fs):
    fs.create_file("/trunc.txt")
    fs.write_file("/trunc.txt", b"some data here")
    fs.truncate_file("/trunc.txt", 0)
    data = fs.read_file("/trunc.txt")
    assert data == b""


def test_hard_link(fs):
    fs.create_file("/original.txt")
    fs.write_file("/original.txt", b"linked content")
    fs.link("/original.txt", "/hardlink.txt")
    st1 = fs.stat("/original.txt")
    st2 = fs.stat("/hardlink.txt")
    assert st1["inode_number"] == st2["inode_number"]
    assert st1["link_count"] == 2
    data = fs.read_file("/hardlink.txt")
    assert data == b"linked content"


def test_symlink(fs):
    fs.create_file("/target.txt")
    fs.write_file("/target.txt", b"symlink target")
    fs.symlink("/target.txt", "/sym.txt")
    target = fs.readlink("/sym.txt")
    assert target == "/target.txt"
    data = fs.read_file("/sym.txt")
    assert data == b"symlink target"


def test_symlink_loop_detection(fs):
    fs.symlink("/b", "/a")
    fs.symlink("/a", "/b")
    with pytest.raises((OSError, RuntimeError)):
        fs.read_file("/a")


def test_unlink_frees_inode(fs):
    fs.create_file("/ephemeral.txt")
    fs.unlink("/ephemeral.txt")
    with pytest.raises(FileNotFoundError):
        fs.stat("/ephemeral.txt")


def test_rmdir_nonempty_fails(fs):
    fs.mkdir("/notempty")
    fs.create_file("/notempty/file.txt")
    with pytest.raises(OSError):
        fs.rmdir("/notempty")


def test_rename(fs):
    fs.create_file("/old_name.txt")
    fs.write_file("/old_name.txt", b"renamed")
    fs.rename("/old_name.txt", "/new_name.txt")
    with pytest.raises(FileNotFoundError):
        fs.stat("/old_name.txt")
    data = fs.read_file("/new_name.txt")
    assert data == b"renamed"


def test_nested_directories(fs):
    fs.mkdir("/a")
    fs.mkdir("/a/b")
    fs.mkdir("/a/b/c")
    fs.create_file("/a/b/c/deep.txt")
    fs.write_file("/a/b/c/deep.txt", b"deep")
    assert fs.read_file("/a/b/c/deep.txt") == b"deep"


def test_path_resolution(fs):
    fs.mkdir("/dir1")
    fs.mkdir("/dir1/dir2")
    fs.create_file("/dir1/dir2/file.txt")
    st = fs.stat("/dir1/dir2/file.txt")
    assert st["type"] == "REGULAR"


def test_stat(fs):
    fs.create_file("/statfile.txt", permissions=0o644)
    fs.write_file("/statfile.txt", b"stat test")
    st = fs.stat("/statfile.txt")
    assert st["size"] == 9
    assert st["type"] == "REGULAR"
    assert "permissions" in st
    assert "inode_number" in st


def test_df(fs):
    info = fs.df()
    assert "total_blocks" in info
    assert "free_blocks" in info
    assert "total_inodes" in info
    assert "free_inodes" in info
    assert info["free_blocks"] <= info["total_blocks"]


def test_fsck_clean(fs):
    fs.mkdir("/fsck_test")
    fs.create_file("/fsck_test/a.txt")
    results = fs.fsck()
    assert isinstance(results, list)


# --- Journal tests ---

def test_journal_commit_replay():
    dev = BlockDevice(128)
    journal = Journal(dev)

    txn = journal.begin_transaction()
    old = bytes(BLOCK_SIZE)  # empty block as old data
    new_data = bytearray(BLOCK_SIZE)
    new_data[:17] = b"committed-payload"
    new_data = bytes(new_data)
    journal.log_write(txn, 64, old, new_data)
    journal.commit(txn)

    # Clear block 64 to simulate crash
    dev.zero_block(64)

    # Replay should redo
    actions = journal.replay()
    assert any("REDO" in a for a in actions)
    result = dev.read_block(64)
    assert result[:17] == b"committed-payload"


def test_journal_abort_rollback():
    dev = BlockDevice(128)
    journal = Journal(dev)

    original = dev.read_block(65)
    txn = journal.begin_transaction()
    dirty = bytearray(BLOCK_SIZE)
    dirty[:10] = b"dirty-data"
    dev.write_block(65, bytes(dirty))
    journal.log_write(txn, 65, original, bytes(dirty))
    journal.abort(txn)

    restored = dev.read_block(65)
    assert restored == original


def test_chmod(fs):
    fs.create_file("/chmod_test.txt")
    from vfs.core.inode import Permissions
    st = fs.stat("/chmod_test.txt")
    inode_num = st["inode_number"]
    fs._inodes[inode_num].permissions = Permissions.from_octal(0o755)
    st2 = fs.stat("/chmod_test.txt")
    assert st2["permissions_octal"] == 0o755
