"""Superblock metadata.

Stores and serializes filesystem-wide metadata such as block counts,
inode counts, mount state, and timestamps. The superblock is always
stored at block index 0.
"""

import struct
import time


SUPERBLOCK_BLOCK: int = 0
"""Block index where the superblock is stored."""

"""Filesystem magic number for identification."""

# Use a valid hex magic number
"""Filesystem magic number."""

# Actually, let's just use a plain integer that's memorable
FILESYSTEM_MAGIC: int = 0x56463546  # "VF5F" in ASCII-ish hex
"""Filesystem magic number for identification and validation."""


class SuperblockState:
    """Filesystem state constants."""
    CLEAN: int = 0
    DIRTY: int = 1
    ERROR: int = 2


class Superblock:
    """Filesystem superblock containing global metadata.

    The superblock holds all filesystem-wide parameters and state. It
    is serialized to a fixed-size binary format using struct.pack.

    Attributes:
        magic: Magic number identifying the filesystem type.
        version: Filesystem format version.
        total_blocks: Total number of data blocks.
        total_inodes: Total number of inodes.
        block_size: Size of each block in bytes.
        inode_size: Size of each inode in bytes.
        blocks_per_group: Blocks per block group.
        inodes_per_group: Inodes per block group.
        free_block_count: Number of free blocks.
        free_inode_count: Number of free inodes.
        mount_count: Number of times the filesystem has been mounted.
        max_mount_count: Maximum mounts before forced fsck.
        state: Current filesystem state (clean/dirty/error).
        created_at: Timestamp when the filesystem was created.
        last_mounted: Timestamp of last mount.
        last_written: Timestamp of last write.
        journal_inode: Inode number of the journal (0 if no journal).
    """

    # Struct format: magic(I) version(H) total_blocks(I) total_inodes(I)
    # block_size(I) inode_size(H) blocks_per_group(I) inodes_per_group(I)
    # free_block_count(I) free_inode_count(I) mount_count(H) max_mount_count(H)
    # state(B) created_at(d) last_mounted(d) last_written(d) journal_inode(I)
    _FORMAT: str = "<IHIIIHIIIIHH B3dI"

    def __init__(
        self,
        magic: int = 0x56463546,
        version: int = 1,
        total_blocks: int = 1024,
        total_inodes: int = 256,
        block_size: int = 4096,
        inode_size: int = 256,
        blocks_per_group: int = 1024,
        inodes_per_group: int = 256,
        free_block_count: int = 0,
        free_inode_count: int = 0,
        mount_count: int = 0,
        max_mount_count: int = 20,
        state: int = 0,
        created_at: float = 0.0,
        last_mounted: float = 0.0,
        last_written: float = 0.0,
        journal_inode: int = 0,
    ) -> None:
        """Initialize superblock with filesystem parameters.

        Args:
            magic: Magic number for filesystem identification.
            version: Format version number.
            total_blocks: Total number of blocks.
            total_inodes: Total number of inodes.
            block_size: Block size in bytes.
            inode_size: Inode size in bytes.
            blocks_per_group: Blocks per block group.
            inodes_per_group: Inodes per block group.
            free_block_count: Current free block count.
            free_inode_count: Current free inode count.
            mount_count: Current mount count.
            max_mount_count: Maximum mount count before fsck.
            state: Filesystem state (clean/dirty/error).
            created_at: Creation timestamp.
            last_mounted: Last mount timestamp.
            last_written: Last write timestamp.
            journal_inode: Journal inode number.
        """
        self.magic: int = magic
        self.version: int = version
        self.total_blocks: int = total_blocks
        self.total_inodes: int = total_inodes
        self.block_size: int = block_size
        self.inode_size: int = inode_size
        self.blocks_per_group: int = blocks_per_group
        self.inodes_per_group: int = inodes_per_group
        self.free_block_count: int = free_block_count
        self.free_inode_count: int = free_inode_count
        self.mount_count: int = mount_count
        self.max_mount_count: int = max_mount_count
        self.state: int = state
        self.created_at: float = created_at or time.time()
        self.last_mounted: float = last_mounted
        self.last_written: float = last_written
        self.journal_inode: int = journal_inode

    def serialize(self) -> bytes:
        """Serialize the superblock to bytes using struct.pack.

        Returns:
            Binary representation of the superblock.
        """
        return struct.pack(
            self._FORMAT,
            self.magic,
            self.version,
            self.total_blocks,
            self.total_inodes,
            self.block_size,
            self.inode_size,
            self.blocks_per_group,
            self.inodes_per_group,
            self.free_block_count,
            self.free_inode_count,
            self.mount_count,
            self.max_mount_count,
            self.state,
            self.created_at,
            self.last_mounted,
            self.last_written,
            self.journal_inode,
        )

    @classmethod
    def deserialize(cls, data: bytes) -> "Superblock":
        """Deserialize a superblock from binary data.

        Args:
            data: Binary data containing a serialized superblock.

        Returns:
            A new Superblock instance.

        Raises:
            struct.error: If data is too short or malformed.
        """
        size = struct.calcsize(cls._FORMAT)
        values = struct.unpack(cls._FORMAT, data[:size])
        return cls(
            magic=values[0],
            version=values[1],
            total_blocks=values[2],
            total_inodes=values[3],
            block_size=values[4],
            inode_size=values[5],
            blocks_per_group=values[6],
            inodes_per_group=values[7],
            free_block_count=values[8],
            free_inode_count=values[9],
            mount_count=values[10],
            max_mount_count=values[11],
            state=values[12],
            created_at=values[13],
            last_mounted=values[14],
            last_written=values[15],
            journal_inode=values[16],
        )

    def __repr__(self) -> str:
        """Return a string representation of the superblock."""
        state_names = {0: "clean", 1: "dirty", 2: "error"}
        return (
            f"Superblock(magic=0x{self.magic:08X}, v{self.version}, "
            f"blocks={self.total_blocks}, inodes={self.total_inodes}, "
            f"free_blocks={self.free_block_count}, "
            f"free_inodes={self.free_inode_count}, "
            f"state={state_names.get(self.state, 'unknown')})"
        )
