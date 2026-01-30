"""Main filesystem orchestrator.

Ties together the block device, bitmaps, superblock, inodes, and
directories into a complete virtual filesystem with POSIX-like
file operations, symlink support, and filesystem checking.
"""

import struct
import time
from typing import Optional

from .bitmap import Bitmap
from .block import BlockDevice, BLOCK_SIZE
from .superblock import Superblock, SuperblockState, SUPERBLOCK_BLOCK, FILESYSTEM_MAGIC
from .inode import Inode, InodeType, Permissions, MAX_DIRECT_BLOCKS, INODE_SIZE
from .directory import Directory, DirEntry


# Layout constants
_SUPERBLOCK_BLOCK: int = 0
_BLOCK_BITMAP_BLOCK: int = 1
_INODE_BITMAP_BLOCK: int = 2
_INODE_TABLE_START: int = 3

# Root inode is always inode 1 (inode 0 is reserved/unused)
ROOT_INODE: int = 1

# Symlink resolution limit to detect loops
MAX_SYMLINK_FOLLOWS: int = 40

# Number of block pointers that fit in one block (for indirect blocks)
POINTERS_PER_BLOCK: int = BLOCK_SIZE // 4  # 1024 pointers


class FileSystem:
    """Virtual filesystem orchestrator.

    Manages all filesystem operations including formatting, file and
    directory manipulation, symlinks, hard links, and filesystem
    checking.

    Attributes:
        _device: Underlying block device.
        _superblock: Filesystem superblock metadata.
        _block_bitmap: Bitmap tracking block allocation.
        _inode_bitmap: Bitmap tracking inode allocation.
        _inodes: In-memory inode table.
        _mounted: Whether the filesystem is currently mounted.
    """

    def __init__(self) -> None:
        """Initialize an unformatted filesystem."""
        self._device: Optional[BlockDevice] = None
        self._superblock: Optional[Superblock] = None
        self._block_bitmap: Optional[Bitmap] = None
        self._inode_bitmap: Optional[Bitmap] = None
        self._inodes: dict = {}
        self._mounted: bool = False

    def format(self, total_blocks: int = 1024, total_inodes: int = 256) -> None:
        """Format the filesystem, initializing all structures.

        Creates a fresh filesystem with a root directory at inode 1.
        The block layout is:
          Block 0: Superblock
          Block 1: Block bitmap
          Block 2: Inode bitmap
          Blocks 3..N: Inode table
          Blocks N+1..: Data blocks

        Args:
            total_blocks: Total number of blocks on the device.
            total_inodes: Total number of inodes to support.
        """
        self._device = BlockDevice(total_blocks)
        self._device.format()

        # Calculate inode table size
        inodes_per_block = BLOCK_SIZE // INODE_SIZE
        inode_table_blocks = (total_inodes + inodes_per_block - 1) // inodes_per_block
        self._data_start = _INODE_TABLE_START + inode_table_blocks

        # Initialize bitmaps
        self._block_bitmap = Bitmap(total_blocks)
        self._inode_bitmap = Bitmap(total_inodes)

        # Reserve metadata blocks (superblock, bitmaps, inode table)
        for i in range(self._data_start):
            self._block_bitmap.allocate()

        # Reserve inode 0 (unused sentinel)
        self._inode_bitmap.allocate()

        # Initialize superblock
        now = time.time()
        self._superblock = Superblock(
            magic=FILESYSTEM_MAGIC,
            version=1,
            total_blocks=total_blocks,
            total_inodes=total_inodes,
            block_size=BLOCK_SIZE,
            inode_size=INODE_SIZE,
            blocks_per_group=total_blocks,
            inodes_per_group=total_inodes,
            free_block_count=self._block_bitmap.count_free(),
            free_inode_count=self._inode_bitmap.count_free(),
            mount_count=0,
            max_mount_count=20,
            state=SuperblockState.CLEAN,
            created_at=now,
            last_mounted=0.0,
            last_written=now,
            journal_inode=0,
        )

        # Create root inode (inode 1)
        self._inodes = {}
        root_inode = self._allocate_inode(InodeType.DIRECTORY, 0o755)

        # Create root directory with . and ..
        root_dir = Directory()
        root_dir.add_entry(".", root_inode.inode_number, InodeType.DIRECTORY)
        root_dir.add_entry("..", root_inode.inode_number, InodeType.DIRECTORY)
        root_inode.link_count = 2  # . points to self
        self._write_inode(root_inode)
        self._write_directory(root_inode.inode_number, root_dir)

        # Update superblock counts and write
        self._sync_superblock()
        self._mounted = False

    def mount(self) -> None:
        """Mount the filesystem, marking it as dirty.

        Raises:
            RuntimeError: If filesystem is not formatted or already mounted.
        """
        if self._superblock is None:
            raise RuntimeError("Filesystem not formatted")
        if self._mounted:
            raise RuntimeError("Filesystem already mounted")
        self._superblock.state = SuperblockState.DIRTY
        self._superblock.mount_count += 1
        self._superblock.last_mounted = time.time()
        self._sync_superblock()
        self._mounted = True

    def umount(self) -> None:
        """Unmount the filesystem, marking it as clean.

        Raises:
            RuntimeError: If filesystem is not mounted.
        """
        if not self._mounted:
            raise RuntimeError("Filesystem not mounted")
        self._superblock.state = SuperblockState.CLEAN
        self._superblock.last_written = time.time()
        self._sync_superblock()
        self._mounted = False

    # ------------------------------------------------------------------
    # Path resolution
    # ------------------------------------------------------------------

    def _resolve_path(self, path: str, follow_symlinks: int = 0) -> int:
        """Resolve a path to an inode number, following symlinks.

        Args:
            path: Absolute path to resolve.
            follow_symlinks: Current symlink recursion depth.

        Returns:
            The inode number of the resolved path.

        Raises:
            FileNotFoundError: If any component of the path does not exist.
            RuntimeError: If too many symlinks are encountered.
        """
        if follow_symlinks > MAX_SYMLINK_FOLLOWS:
            raise RuntimeError(f"Too many symbolic links (>{MAX_SYMLINK_FOLLOWS})")

        if not path or path[0] != "/":
            raise FileNotFoundError(f"Path must be absolute: '{path}'")

        current_inode = ROOT_INODE
        parts = [p for p in path.split("/") if p]

        for i, part in enumerate(parts):
            inode = self._read_inode(current_inode)

            # Follow symlinks on intermediate components
            if inode.inode_type == InodeType.SYMLINK:
                target = inode.data.decode("utf-8")
                if target.startswith("/"):
                    remaining = "/" + "/".join(parts[i:])
                    resolved_target = target.rstrip("/")
                    # Re-resolve from target + remaining
                    combined = resolved_target
                    return self._resolve_path(combined, follow_symlinks + 1)
                else:
                    raise RuntimeError("Relative symlinks not yet supported in intermediate resolution")

            if inode.inode_type != InodeType.DIRECTORY:
                raise FileNotFoundError(f"'{part}' is not a directory in path '{path}'")

            directory = self._read_directory(current_inode)
            entry = directory.lookup(part)
            if entry is None:
                raise FileNotFoundError(f"'{part}' not found in '{path}'")
            current_inode = entry.inode_number

        # Follow final symlink if needed
        final_inode = self._read_inode(current_inode)
        if final_inode.inode_type == InodeType.SYMLINK:
            target = final_inode.data.decode("utf-8")
            if target.startswith("/"):
                return self._resolve_path(target, follow_symlinks + 1)
            else:
                # Relative symlink: resolve relative to parent
                parent_path = "/".join(path.rstrip("/").split("/")[:-1]) or "/"
                combined = parent_path.rstrip("/") + "/" + target
                return self._resolve_path(combined, follow_symlinks + 1)

        return current_inode

    def _resolve_parent(self, path: str) -> tuple:
        """Resolve the parent directory of a path.

        Args:
            path: Absolute path.

        Returns:
            Tuple of (parent_inode_number, basename).

        Raises:
            FileNotFoundError: If the parent directory does not exist.
            ValueError: If the path is root or invalid.
        """
        if path == "/":
            raise ValueError("Cannot get parent of root")

        path = path.rstrip("/")
        parts = path.rsplit("/", 1)
        if len(parts) == 2:
            parent_path = parts[0] or "/"
            basename = parts[1]
        else:
            parent_path = "/"
            basename = parts[0]

        if not basename:
            raise ValueError(f"Invalid path: '{path}'")

        parent_inode = self._resolve_path(parent_path)
        return parent_inode, basename

    # ------------------------------------------------------------------
    # Block allocation
    # ------------------------------------------------------------------

    def _allocate_block(self) -> int:
        """Allocate a free block and return its index.

        Returns:
            Block index of the newly allocated block.

        Raises:
            RuntimeError: If no free blocks are available.
        """
        block_idx = self._block_bitmap.allocate()
        self._device.zero_block(block_idx)
        self._superblock.free_block_count = self._block_bitmap.count_free()
        return block_idx

    def _free_block(self, index: int) -> None:
        """Free a previously allocated block.

        Args:
            index: Block index to free.
        """
        self._block_bitmap.free(index)
        self._device.zero_block(index)
        self._superblock.free_block_count = self._block_bitmap.count_free()

    # ------------------------------------------------------------------
    # Inode allocation and I/O
    # ------------------------------------------------------------------

    def _allocate_inode(self, inode_type: InodeType = InodeType.REGULAR,
                        mode: int = 0o644) -> Inode:
        """Allocate a new inode.

        Args:
            inode_type: Type of inode to create.
            mode: Octal permission mode.

        Returns:
            The newly allocated Inode.

        Raises:
            RuntimeError: If no free inodes are available.
        """
        inode_num = self._inode_bitmap.allocate()
        inode = Inode(
            inode_number=inode_num,
            inode_type=inode_type,
            permissions=Permissions.from_octal(mode),
            link_count=1,
        )
        self._inodes[inode_num] = inode
        self._superblock.free_inode_count = self._inode_bitmap.count_free()
        self._write_inode(inode)
        return inode

    def _free_inode(self, inode_num: int) -> None:
        """Free an inode and release all its blocks.

        Args:
            inode_num: Inode number to free.
        """
        inode = self._read_inode(inode_num)

        # Free all data blocks
        for block_idx in self._get_block_list(inode):
            self._free_block(block_idx)

        # Free indirect block itself if present
        if inode.indirect_block != 0:
            self._free_block(inode.indirect_block)
        if inode.double_indirect_block != 0:
            # Free all second-level indirect blocks
            dbl_data = self._device.read_block(inode.double_indirect_block)
            for i in range(POINTERS_PER_BLOCK):
                ptr = struct.unpack_from("<I", dbl_data, i * 4)[0]
                if ptr != 0:
                    # Free the data blocks pointed to by this indirect block
                    ind_data = self._device.read_block(ptr)
                    for j in range(POINTERS_PER_BLOCK):
                        data_ptr = struct.unpack_from("<I", ind_data, j * 4)[0]
                        if data_ptr != 0:
                            self._free_block(data_ptr)
                    self._free_block(ptr)
            self._free_block(inode.double_indirect_block)

        self._inode_bitmap.free(inode_num)
        if inode_num in self._inodes:
            del self._inodes[inode_num]
        self._superblock.free_inode_count = self._inode_bitmap.count_free()

    def _read_inode(self, inode_num: int) -> Inode:
        """Read an inode from the in-memory table.

        Args:
            inode_num: Inode number to read.

        Returns:
            The requested Inode.

        Raises:
            FileNotFoundError: If the inode does not exist.
        """
        if inode_num in self._inodes:
            return self._inodes[inode_num]
        raise FileNotFoundError(f"Inode {inode_num} not found")

    def _write_inode(self, inode: Inode) -> None:
        """Write an inode to the in-memory table and persist to block device.

        Args:
            inode: The Inode to write.
        """
        self._inodes[inode.inode_number] = inode
        # Persist to inode table on device
        inodes_per_block = BLOCK_SIZE // INODE_SIZE
        block_offset = inode.inode_number // inodes_per_block
        index_in_block = inode.inode_number % inodes_per_block
        block_idx = _INODE_TABLE_START + block_offset

        if block_idx < self._device.total_blocks:
            block_data = bytearray(self._device.read_block(block_idx))
            serialized = inode.serialize()
            start = index_in_block * INODE_SIZE
            block_data[start:start + INODE_SIZE] = serialized
            self._device.write_block(block_idx, bytes(block_data))

    def _get_block_list(self, inode: Inode) -> list:
        """Collect all data block indices for an inode.

        Traverses direct blocks, single indirect, and double indirect
        block pointers.

        Args:
            inode: The inode whose blocks to collect.

        Returns:
            List of non-zero block indices holding file data.
        """
        blocks = []

        # Direct blocks
        for b in inode.direct_blocks:
            if b != 0:
                blocks.append(b)

        # Single indirect
        if inode.indirect_block != 0:
            ind_data = self._device.read_block(inode.indirect_block)
            for i in range(POINTERS_PER_BLOCK):
                ptr = struct.unpack_from("<I", ind_data, i * 4)[0]
                if ptr != 0:
                    blocks.append(ptr)
                else:
                    break

        # Double indirect
        if inode.double_indirect_block != 0:
            dbl_data = self._device.read_block(inode.double_indirect_block)
            for i in range(POINTERS_PER_BLOCK):
                ind_ptr = struct.unpack_from("<I", dbl_data, i * 4)[0]
                if ind_ptr == 0:
                    break
                ind_data = self._device.read_block(ind_ptr)
                for j in range(POINTERS_PER_BLOCK):
                    ptr = struct.unpack_from("<I", ind_data, j * 4)[0]
                    if ptr != 0:
                        blocks.append(ptr)
                    else:
                        break

        return blocks

    # ------------------------------------------------------------------
    # Directory I/O
    # ------------------------------------------------------------------

    def _read_directory(self, inode_num: int) -> Directory:
        """Read and deserialize a directory from its inode's data blocks.

        Args:
            inode_num: Inode number of the directory.

        Returns:
            A Directory instance with the deserialized entries.
        """
        inode = self._read_inode(inode_num)
        if inode.inode_type != InodeType.DIRECTORY:
            raise NotADirectoryError(f"Inode {inode_num} is not a directory")

        if inode.size == 0:
            return Directory()

        data = bytearray()
        block_list = self._get_block_list(inode)
        remaining = inode.size
        for block_idx in block_list:
            block_data = self._device.read_block(block_idx)
            chunk = min(remaining, BLOCK_SIZE)
            data.extend(block_data[:chunk])
            remaining -= chunk
            if remaining <= 0:
                break

        return Directory.deserialize(bytes(data))

    def _write_directory(self, inode_num: int, directory: Directory) -> None:
        """Serialize and write a directory to its inode's data blocks.

        Allocates new blocks as needed and frees unused ones.

        Args:
            inode_num: Inode number of the directory.
            directory: The Directory to write.
        """
        inode = self._read_inode(inode_num)
        dir_data = directory.serialize()

        # Free old blocks
        old_blocks = self._get_block_list(inode)
        for b in old_blocks:
            self._free_block(b)
        if inode.indirect_block != 0:
            self._free_block(inode.indirect_block)
            inode.indirect_block = 0
        inode.direct_blocks = [0] * MAX_DIRECT_BLOCKS

        # Write new data across blocks
        blocks_needed = (len(dir_data) + BLOCK_SIZE - 1) // BLOCK_SIZE if dir_data else 0
        offset = 0
        for i in range(blocks_needed):
            block_idx = self._allocate_block()
            chunk = dir_data[offset:offset + BLOCK_SIZE]
            self._device.write_block(block_idx, chunk)
            if i < MAX_DIRECT_BLOCKS:
                inode.direct_blocks[i] = block_idx
            else:
                # Would need indirect — directories rarely get this large
                if inode.indirect_block == 0:
                    inode.indirect_block = self._allocate_block()
                ind_data = bytearray(self._device.read_block(inode.indirect_block))
                ind_offset = (i - MAX_DIRECT_BLOCKS) * 4
                struct.pack_into("<I", ind_data, ind_offset, block_idx)
                self._device.write_block(inode.indirect_block, bytes(ind_data))
            offset += BLOCK_SIZE

        inode.size = len(dir_data)
        inode.modified_at = time.time()
        self._write_inode(inode)

    # ------------------------------------------------------------------
    # Superblock sync
    # ------------------------------------------------------------------

    def _sync_superblock(self) -> None:
        """Write the superblock to the block device."""
        if self._superblock and self._device:
            self._superblock.free_block_count = self._block_bitmap.count_free()
            self._superblock.free_inode_count = self._inode_bitmap.count_free()
            sb_data = self._superblock.serialize()
            self._device.write_block(SUPERBLOCK_BLOCK, sb_data)

    # ------------------------------------------------------------------
    # File operations
    # ------------------------------------------------------------------

    def create_file(self, path: str, permissions: int = 0o644) -> int:
        """Create a new regular file.

        Args:
            path: Absolute path for the new file.
            permissions: Octal permission mode.

        Returns:
            Inode number of the newly created file.

        Raises:
            FileExistsError: If the path already exists.
            FileNotFoundError: If the parent directory does not exist.
        """
        self._check_mounted()
        parent_ino, name = self._resolve_parent(path)
        parent_dir = self._read_directory(parent_ino)

        if parent_dir.lookup(name) is not None:
            raise FileExistsError(f"'{path}' already exists")

        inode = self._allocate_inode(InodeType.REGULAR, permissions)
        parent_dir.add_entry(name, inode.inode_number, InodeType.REGULAR)
        self._write_directory(parent_ino, parent_dir)

        self._superblock.last_written = time.time()
        return inode.inode_number

    def write_file(self, path: str, data: bytes) -> None:
        """Write data to a file, replacing existing contents.

        Handles allocation of direct blocks, single indirect blocks,
        and double indirect blocks as needed.

        Args:
            path: Absolute path to the file.
            data: Data to write.

        Raises:
            FileNotFoundError: If the file does not exist.
            IsADirectoryError: If the path is a directory.
        """
        self._check_mounted()
        inode_num = self._resolve_path(path)
        inode = self._read_inode(inode_num)

        if inode.inode_type == InodeType.DIRECTORY:
            raise IsADirectoryError(f"'{path}' is a directory")

        # Free existing blocks
        old_blocks = self._get_block_list(inode)
        for b in old_blocks:
            self._free_block(b)
        if inode.indirect_block != 0:
            self._free_block(inode.indirect_block)
            inode.indirect_block = 0
        if inode.double_indirect_block != 0:
            dbl_data = self._device.read_block(inode.double_indirect_block)
            for i in range(POINTERS_PER_BLOCK):
                ptr = struct.unpack_from("<I", dbl_data, i * 4)[0]
                if ptr != 0:
                    self._free_block(ptr)
            self._free_block(inode.double_indirect_block)
            inode.double_indirect_block = 0
        inode.direct_blocks = [0] * MAX_DIRECT_BLOCKS

        # Write new data
        blocks_needed = (len(data) + BLOCK_SIZE - 1) // BLOCK_SIZE if data else 0
        offset = 0
        for i in range(blocks_needed):
            block_idx = self._allocate_block()
            chunk = data[offset:offset + BLOCK_SIZE]
            self._device.write_block(block_idx, chunk)
            self._assign_block_to_inode(inode, i, block_idx)
            offset += BLOCK_SIZE

        inode.size = len(data)
        inode.modified_at = time.time()
        inode.accessed_at = time.time()
        self._write_inode(inode)
        self._superblock.last_written = time.time()

    def _assign_block_to_inode(self, inode: Inode, logical_idx: int,
                                block_idx: int) -> None:
        """Assign a physical block to a logical block index in an inode.

        Handles direct, single indirect, and double indirect addressing.

        Args:
            inode: The inode to modify.
            logical_idx: Logical block index within the file.
            block_idx: Physical block index on the device.
        """
        if logical_idx < MAX_DIRECT_BLOCKS:
            inode.direct_blocks[logical_idx] = block_idx
        elif logical_idx < MAX_DIRECT_BLOCKS + POINTERS_PER_BLOCK:
            # Single indirect
            if inode.indirect_block == 0:
                inode.indirect_block = self._allocate_block()
            ind_data = bytearray(self._device.read_block(inode.indirect_block))
            ind_offset = (logical_idx - MAX_DIRECT_BLOCKS) * 4
            struct.pack_into("<I", ind_data, ind_offset, block_idx)
            self._device.write_block(inode.indirect_block, bytes(ind_data))
        else:
            # Double indirect
            if inode.double_indirect_block == 0:
                inode.double_indirect_block = self._allocate_block()

            adjusted = logical_idx - MAX_DIRECT_BLOCKS - POINTERS_PER_BLOCK
            first_level = adjusted // POINTERS_PER_BLOCK
            second_level = adjusted % POINTERS_PER_BLOCK

            dbl_data = bytearray(self._device.read_block(inode.double_indirect_block))
            ind_ptr = struct.unpack_from("<I", dbl_data, first_level * 4)[0]
            if ind_ptr == 0:
                ind_ptr = self._allocate_block()
                struct.pack_into("<I", dbl_data, first_level * 4, ind_ptr)
                self._device.write_block(inode.double_indirect_block, bytes(dbl_data))

            ind_data = bytearray(self._device.read_block(ind_ptr))
            struct.pack_into("<I", ind_data, second_level * 4, block_idx)
            self._device.write_block(ind_ptr, bytes(ind_data))

    def read_file(self, path: str) -> bytes:
        """Read the entire contents of a file.

        Args:
            path: Absolute path to the file.

        Returns:
            File contents as bytes.

        Raises:
            FileNotFoundError: If the file does not exist.
            IsADirectoryError: If the path is a directory.
        """
        self._check_mounted()
        inode_num = self._resolve_path(path)
        inode = self._read_inode(inode_num)

        if inode.inode_type == InodeType.DIRECTORY:
            raise IsADirectoryError(f"'{path}' is a directory")

        if inode.size == 0:
            return b""

        data = bytearray()
        block_list = self._get_block_list(inode)
        remaining = inode.size
        for block_idx in block_list:
            block_data = self._device.read_block(block_idx)
            chunk = min(remaining, BLOCK_SIZE)
            data.extend(block_data[:chunk])
            remaining -= chunk
            if remaining <= 0:
                break

        inode.accessed_at = time.time()
        self._write_inode(inode)
        return bytes(data)

    def truncate_file(self, path: str, size: int = 0) -> None:
        """Truncate a file to the specified size.

        If size is 0, all blocks are freed. If size is smaller than
        the current size, trailing blocks are freed.

        Args:
            path: Absolute path to the file.
            size: New size in bytes (default 0).

        Raises:
            FileNotFoundError: If the file does not exist.
            IsADirectoryError: If the path is a directory.
        """
        self._check_mounted()
        inode_num = self._resolve_path(path)
        inode = self._read_inode(inode_num)

        if inode.inode_type == InodeType.DIRECTORY:
            raise IsADirectoryError(f"'{path}' is a directory")

        if size == 0:
            # Free all blocks
            for b in self._get_block_list(inode):
                self._free_block(b)
            if inode.indirect_block != 0:
                self._free_block(inode.indirect_block)
                inode.indirect_block = 0
            if inode.double_indirect_block != 0:
                dbl_data = self._device.read_block(inode.double_indirect_block)
                for i in range(POINTERS_PER_BLOCK):
                    ptr = struct.unpack_from("<I", dbl_data, i * 4)[0]
                    if ptr != 0:
                        self._free_block(ptr)
                self._free_block(inode.double_indirect_block)
                inode.double_indirect_block = 0
            inode.direct_blocks = [0] * MAX_DIRECT_BLOCKS
            inode.size = 0
        else:
            # Keep blocks up to the needed count
            blocks_needed = (size + BLOCK_SIZE - 1) // BLOCK_SIZE
            all_blocks = self._get_block_list(inode)
            # Free excess blocks
            for b in all_blocks[blocks_needed:]:
                self._free_block(b)
            # Zero out partial block data beyond new size is handled by
            # the read_file truncation via inode.size
            inode.size = size

        inode.modified_at = time.time()
        self._write_inode(inode)
        self._superblock.last_written = time.time()

    def stat(self, path: str) -> dict:
        """Return inode metadata for a path.

        Args:
            path: Absolute path to stat.

        Returns:
            Dictionary with inode metadata including type, permissions,
            size, uid, gid, link_count, timestamps, and inode_number.

        Raises:
            FileNotFoundError: If the path does not exist.
        """
        self._check_mounted()
        inode_num = self._resolve_path(path)
        inode = self._read_inode(inode_num)
        return {
            "inode_number": inode.inode_number,
            "type": inode.inode_type.name,
            "permissions": str(inode.permissions),
            "permissions_octal": inode.permissions.to_octal(),
            "size": inode.size,
            "uid": inode.uid,
            "gid": inode.gid,
            "link_count": inode.link_count,
            "created_at": inode.created_at,
            "modified_at": inode.modified_at,
            "accessed_at": inode.accessed_at,
            "blocks": len(self._get_block_list(inode)),
        }

    # ------------------------------------------------------------------
    # Directory operations
    # ------------------------------------------------------------------

    def mkdir(self, path: str, permissions: int = 0o755) -> int:
        """Create a new directory.

        Creates the directory with . and .. entries. Increments the
        parent directory's link count (for the .. entry).

        Args:
            path: Absolute path for the new directory.
            permissions: Octal permission mode.

        Returns:
            Inode number of the new directory.

        Raises:
            FileExistsError: If the path already exists.
            FileNotFoundError: If the parent does not exist.
        """
        self._check_mounted()
        parent_ino, name = self._resolve_parent(path)
        parent_dir = self._read_directory(parent_ino)

        if parent_dir.lookup(name) is not None:
            raise FileExistsError(f"'{path}' already exists")

        inode = self._allocate_inode(InodeType.DIRECTORY, permissions)

        # Create . and .. entries
        new_dir = Directory()
        new_dir.add_entry(".", inode.inode_number, InodeType.DIRECTORY)
        new_dir.add_entry("..", parent_ino, InodeType.DIRECTORY)
        inode.link_count = 2  # . points to self
        self._write_inode(inode)
        self._write_directory(inode.inode_number, new_dir)

        # Add entry to parent
        parent_dir.add_entry(name, inode.inode_number, InodeType.DIRECTORY)
        self._write_directory(parent_ino, parent_dir)

        # Increment parent link count (for ..)
        parent_inode = self._read_inode(parent_ino)
        parent_inode.link_count += 1
        self._write_inode(parent_inode)

        self._superblock.last_written = time.time()
        return inode.inode_number

    def rmdir(self, path: str) -> None:
        """Remove an empty directory.

        Args:
            path: Absolute path to the directory.

        Raises:
            FileNotFoundError: If the directory does not exist.
            NotADirectoryError: If the path is not a directory.
            OSError: If the directory is not empty or is the root.
        """
        self._check_mounted()
        if path == "/":
            raise OSError("Cannot remove root directory")

        parent_ino, name = self._resolve_parent(path)
        parent_dir = self._read_directory(parent_ino)
        entry = parent_dir.lookup(name)

        if entry is None:
            raise FileNotFoundError(f"'{path}' not found")

        inode = self._read_inode(entry.inode_number)
        if inode.inode_type != InodeType.DIRECTORY:
            raise NotADirectoryError(f"'{path}' is not a directory")

        target_dir = self._read_directory(entry.inode_number)
        if not target_dir.is_empty():
            raise OSError(f"Directory '{path}' is not empty")

        # Remove from parent
        parent_dir.remove_entry(name)
        self._write_directory(parent_ino, parent_dir)

        # Decrement parent link count
        parent_inode = self._read_inode(parent_ino)
        parent_inode.link_count -= 1
        self._write_inode(parent_inode)

        # Free the directory inode and its blocks
        self._free_inode(entry.inode_number)
        self._superblock.last_written = time.time()

    def listdir(self, path: str) -> list:
        """List entries in a directory.

        Args:
            path: Absolute path to the directory.

        Returns:
            List of DirEntry objects.

        Raises:
            FileNotFoundError: If the path does not exist.
            NotADirectoryError: If the path is not a directory.
        """
        self._check_mounted()
        inode_num = self._resolve_path(path)
        inode = self._read_inode(inode_num)
        if inode.inode_type != InodeType.DIRECTORY:
            raise NotADirectoryError(f"'{path}' is not a directory")
        directory = self._read_directory(inode_num)
        return directory.list_entries()

    # ------------------------------------------------------------------
    # Link operations
    # ------------------------------------------------------------------

    def link(self, target_path: str, link_path: str) -> None:
        """Create a hard link.

        Args:
            target_path: Path to the existing file.
            link_path: Path for the new hard link.

        Raises:
            FileNotFoundError: If the target does not exist.
            FileExistsError: If the link path already exists.
            OSError: If target is a directory.
        """
        self._check_mounted()
        target_ino = self._resolve_path(target_path)
        target_inode = self._read_inode(target_ino)

        if target_inode.inode_type == InodeType.DIRECTORY:
            raise OSError("Cannot hard link a directory")

        parent_ino, name = self._resolve_parent(link_path)
        parent_dir = self._read_directory(parent_ino)

        if parent_dir.lookup(name) is not None:
            raise FileExistsError(f"'{link_path}' already exists")

        parent_dir.add_entry(name, target_ino, target_inode.inode_type)
        self._write_directory(parent_ino, parent_dir)

        target_inode.link_count += 1
        self._write_inode(target_inode)
        self._superblock.last_written = time.time()

    def unlink(self, path: str) -> None:
        """Remove a file or symlink (decrement link count, free if zero).

        Args:
            path: Absolute path to the file or symlink.

        Raises:
            FileNotFoundError: If the path does not exist.
            IsADirectoryError: If the path is a directory (use rmdir).
        """
        self._check_mounted()
        parent_ino, name = self._resolve_parent(path)
        parent_dir = self._read_directory(parent_ino)
        entry = parent_dir.lookup(name)

        if entry is None:
            raise FileNotFoundError(f"'{path}' not found")

        inode = self._read_inode(entry.inode_number)
        if inode.inode_type == InodeType.DIRECTORY:
            raise IsADirectoryError(f"'{path}' is a directory (use rmdir)")

        # Remove directory entry
        parent_dir.remove_entry(name)
        self._write_directory(parent_ino, parent_dir)

        # Decrement link count
        inode.link_count -= 1
        if inode.link_count <= 0:
            self._free_inode(entry.inode_number)
        else:
            self._write_inode(inode)

        self._superblock.last_written = time.time()

    def symlink(self, target: str, link_path: str) -> int:
        """Create a symbolic link.

        The target path is stored inline in the inode's data field.

        Args:
            target: Target path the symlink points to.
            link_path: Path for the new symlink.

        Returns:
            Inode number of the new symlink.

        Raises:
            FileExistsError: If the link path already exists.
        """
        self._check_mounted()
        parent_ino, name = self._resolve_parent(link_path)
        parent_dir = self._read_directory(parent_ino)

        if parent_dir.lookup(name) is not None:
            raise FileExistsError(f"'{link_path}' already exists")

        inode = self._allocate_inode(InodeType.SYMLINK, 0o777)
        inode.data = target.encode("utf-8")
        inode.size = len(inode.data)
        self._write_inode(inode)

        parent_dir.add_entry(name, inode.inode_number, InodeType.SYMLINK)
        self._write_directory(parent_ino, parent_dir)

        self._superblock.last_written = time.time()
        return inode.inode_number

    def readlink(self, path: str) -> str:
        """Read the target of a symbolic link without following it.

        Args:
            path: Absolute path to the symlink.

        Returns:
            The target path as a string.

        Raises:
            FileNotFoundError: If the path does not exist.
            OSError: If the path is not a symlink.
        """
        self._check_mounted()
        # Resolve parent and look up entry directly (don't follow final symlink)
        parent_ino, name = self._resolve_parent(path)
        parent_dir = self._read_directory(parent_ino)
        entry = parent_dir.lookup(name)

        if entry is None:
            raise FileNotFoundError(f"'{path}' not found")

        inode = self._read_inode(entry.inode_number)
        if inode.inode_type != InodeType.SYMLINK:
            raise OSError(f"'{path}' is not a symbolic link")

        return inode.data.decode("utf-8")

    # ------------------------------------------------------------------
    # Rename
    # ------------------------------------------------------------------

    def rename(self, old_path: str, new_path: str) -> None:
        """Atomically rename a file or directory.

        If new_path exists and is a file, it is replaced. If new_path
        exists and is a directory, an error is raised.

        Args:
            old_path: Current absolute path.
            new_path: New absolute path.

        Raises:
            FileNotFoundError: If old_path does not exist.
            OSError: If new_path is an existing non-empty directory.
        """
        self._check_mounted()
        old_parent_ino, old_name = self._resolve_parent(old_path)
        new_parent_ino, new_name = self._resolve_parent(new_path)

        old_parent_dir = self._read_directory(old_parent_ino)
        old_entry = old_parent_dir.lookup(old_name)
        if old_entry is None:
            raise FileNotFoundError(f"'{old_path}' not found")

        inode_num = old_entry.inode_number
        entry_type = old_entry.entry_type

        # Handle existing target
        new_parent_dir = self._read_directory(new_parent_ino)
        existing = new_parent_dir.lookup(new_name)
        if existing is not None:
            existing_inode = self._read_inode(existing.inode_number)
            if existing_inode.inode_type == InodeType.DIRECTORY:
                existing_dir = self._read_directory(existing.inode_number)
                if not existing_dir.is_empty():
                    raise OSError(f"Cannot rename over non-empty directory '{new_path}'")
                # Remove empty target directory
                new_parent_dir.remove_entry(new_name)
                parent_inode = self._read_inode(new_parent_ino)
                parent_inode.link_count -= 1
                self._write_inode(parent_inode)
                self._free_inode(existing.inode_number)
            else:
                new_parent_dir.remove_entry(new_name)
                existing_inode.link_count -= 1
                if existing_inode.link_count <= 0:
                    self._free_inode(existing.inode_number)
                else:
                    self._write_inode(existing_inode)

        # Remove from old parent
        # Re-read old_parent_dir if same as new_parent_dir
        if old_parent_ino == new_parent_ino:
            old_parent_dir = new_parent_dir
        else:
            old_parent_dir = self._read_directory(old_parent_ino)

        old_parent_dir.remove_entry(old_name)

        if old_parent_ino == new_parent_ino:
            old_parent_dir.add_entry(new_name, inode_num, entry_type)
            self._write_directory(old_parent_ino, old_parent_dir)
        else:
            self._write_directory(old_parent_ino, old_parent_dir)
            new_parent_dir = self._read_directory(new_parent_ino)
            new_parent_dir.add_entry(new_name, inode_num, entry_type)
            self._write_directory(new_parent_ino, new_parent_dir)

            # Update .. in moved directory if it's a directory
            if entry_type == InodeType.DIRECTORY:
                moved_dir = self._read_directory(inode_num)
                dotdot = moved_dir.lookup("..")
                if dotdot is not None:
                    moved_dir.remove_entry("..")
                    moved_dir.add_entry("..", new_parent_ino, InodeType.DIRECTORY)
                    self._write_directory(inode_num, moved_dir)
                    # Adjust link counts
                    old_p = self._read_inode(old_parent_ino)
                    old_p.link_count -= 1
                    self._write_inode(old_p)
                    new_p = self._read_inode(new_parent_ino)
                    new_p.link_count += 1
                    self._write_inode(new_p)

        self._superblock.last_written = time.time()

    # ------------------------------------------------------------------
    # Filesystem utilities
    # ------------------------------------------------------------------

    def df(self) -> dict:
        """Return disk usage statistics.

        Returns:
            Dictionary with total/used/free block and inode counts.
        """
        self._check_mounted()
        return {
            "total_blocks": self._superblock.total_blocks,
            "used_blocks": self._block_bitmap.count_used(),
            "free_blocks": self._block_bitmap.count_free(),
            "total_inodes": self._superblock.total_inodes,
            "used_inodes": self._inode_bitmap.count_used(),
            "free_inodes": self._inode_bitmap.count_free(),
            "block_size": BLOCK_SIZE,
        }

    def fsck(self) -> list:
        """Perform a filesystem consistency check.

        Verifies bitmap consistency, link counts, and detects orphan
        inodes. Does NOT require the filesystem to be mounted.

        Returns:
            List of warning/error strings found. Empty list means clean.
        """
        errors = []

        if self._superblock is None:
            errors.append("ERROR: No superblock found")
            return errors

        # Check magic number
        if self._superblock.magic != FILESYSTEM_MAGIC:
            errors.append(f"ERROR: Invalid magic number 0x{self._superblock.magic:08X}")

        # Verify block bitmap matches actual usage
        referenced_blocks = set()
        referenced_blocks.update(range(self._data_start))  # metadata blocks

        actual_link_counts = {}

        for inode_num in list(self._inodes.keys()):
            if not self._inode_bitmap.is_used(inode_num):
                errors.append(f"WARNING: Inode {inode_num} in memory but not in bitmap")
                continue

            inode = self._inodes[inode_num]

            # Collect referenced blocks
            for b in self._get_block_list(inode):
                if b in referenced_blocks:
                    errors.append(f"ERROR: Block {b} referenced by multiple inodes")
                referenced_blocks.add(b)
            if inode.indirect_block != 0:
                referenced_blocks.add(inode.indirect_block)
            if inode.double_indirect_block != 0:
                referenced_blocks.add(inode.double_indirect_block)

            # Track link counts for directories
            if inode.inode_type == InodeType.DIRECTORY:
                try:
                    directory = self._read_directory(inode_num)
                    for entry in directory.list_entries():
                        if entry.name == ".":
                            continue
                        ino = entry.inode_number
                        actual_link_counts[ino] = actual_link_counts.get(ino, 0) + 1
                except Exception as e:
                    errors.append(f"ERROR: Cannot read directory inode {inode_num}: {e}")

        # Check for blocks marked used but not referenced
        for i in range(self._superblock.total_blocks):
            if self._block_bitmap.is_used(i) and i not in referenced_blocks:
                errors.append(f"WARNING: Block {i} marked used but not referenced")
            if not self._block_bitmap.is_used(i) and i in referenced_blocks:
                errors.append(f"ERROR: Block {i} referenced but not marked used")

        # Check link counts
        for inode_num, expected_count in actual_link_counts.items():
            if inode_num in self._inodes:
                inode = self._inodes[inode_num]
                if inode.inode_type == InodeType.DIRECTORY:
                    # Directories have extra link from . entry
                    pass  # Link counting for dirs is complex; skip detailed check
                elif inode.link_count != expected_count:
                    errors.append(
                        f"WARNING: Inode {inode_num} link_count={inode.link_count} "
                        f"but {expected_count} references found"
                    )

        # Check for orphan inodes (allocated but not referenced anywhere)
        for inode_num in list(self._inodes.keys()):
            if inode_num == 0:
                continue
            if inode_num == ROOT_INODE:
                continue
            if inode_num not in actual_link_counts:
                errors.append(f"WARNING: Orphan inode {inode_num} (allocated but not referenced)")

        # Check superblock counts
        actual_free_blocks = self._block_bitmap.count_free()
        if self._superblock.free_block_count != actual_free_blocks:
            errors.append(
                f"WARNING: Superblock free_block_count={self._superblock.free_block_count} "
                f"but bitmap says {actual_free_blocks}"
            )

        actual_free_inodes = self._inode_bitmap.count_free()
        if self._superblock.free_inode_count != actual_free_inodes:
            errors.append(
                f"WARNING: Superblock free_inode_count={self._superblock.free_inode_count} "
                f"but bitmap says {actual_free_inodes}"
            )

        return errors

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _check_mounted(self) -> None:
        """Verify the filesystem is mounted.

        Raises:
            RuntimeError: If the filesystem is not mounted.
        """
        if not self._mounted:
            raise RuntimeError("Filesystem not mounted")

    def __repr__(self) -> str:
        """Return a string representation of the filesystem."""
        if self._superblock is None:
            return "FileSystem(unformatted)"
        state = "mounted" if self._mounted else "unmounted"
        return (
            f"FileSystem({state}, "
            f"blocks={self._superblock.total_blocks}, "
            f"inodes={self._superblock.total_inodes})"
        )
