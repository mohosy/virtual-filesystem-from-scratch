"""Inode structure.

Defines the on-disk inode format including file type, permissions,
timestamps, and block pointers. Supports direct blocks, single
indirect, and double indirect block addressing.
"""

import struct
import time
from enum import IntEnum
from typing import Optional


MAX_DIRECT_BLOCKS: int = 12
"""Maximum number of direct block pointers in an inode."""

INODE_SIZE: int = 256
"""On-disk size of an inode in bytes."""


class InodeType(IntEnum):
    """File type stored in an inode."""
    REGULAR = 0
    DIRECTORY = 1
    SYMLINK = 2


class Permissions:
    """Unix-style file permissions (rwxrwxrwx).

    Attributes:
        owner_read: Owner read permission.
        owner_write: Owner write permission.
        owner_execute: Owner execute permission.
        group_read: Group read permission.
        group_write: Group write permission.
        group_execute: Group execute permission.
        other_read: Other read permission.
        other_write: Other write permission.
        other_execute: Other execute permission.
    """

    def __init__(
        self,
        owner_read: bool = True,
        owner_write: bool = True,
        owner_execute: bool = False,
        group_read: bool = True,
        group_write: bool = False,
        group_execute: bool = False,
        other_read: bool = True,
        other_write: bool = False,
        other_execute: bool = False,
    ) -> None:
        """Initialize permissions with individual flags.

        Args:
            owner_read: Owner read permission.
            owner_write: Owner write permission.
            owner_execute: Owner execute permission.
            group_read: Group read permission.
            group_write: Group write permission.
            group_execute: Group execute permission.
            other_read: Other read permission.
            other_write: Other write permission.
            other_execute: Other execute permission.
        """
        self.owner_read: bool = owner_read
        self.owner_write: bool = owner_write
        self.owner_execute: bool = owner_execute
        self.group_read: bool = group_read
        self.group_write: bool = group_write
        self.group_execute: bool = group_execute
        self.other_read: bool = other_read
        self.other_write: bool = other_write
        self.other_execute: bool = other_execute

    def to_octal(self) -> int:
        """Convert permissions to an octal integer (e.g. 0o755).

        Returns:
            Octal permission value.
        """
        owner = (
            (4 if self.owner_read else 0)
            | (2 if self.owner_write else 0)
            | (1 if self.owner_execute else 0)
        )
        group = (
            (4 if self.group_read else 0)
            | (2 if self.group_write else 0)
            | (1 if self.group_execute else 0)
        )
        other = (
            (4 if self.other_read else 0)
            | (2 if self.other_write else 0)
            | (1 if self.other_execute else 0)
        )
        return owner * 64 + group * 8 + other

    @classmethod
    def from_octal(cls, mode: int) -> "Permissions":
        """Create Permissions from an octal mode integer.

        Args:
            mode: Octal permission value (e.g. 0o755).

        Returns:
            A new Permissions instance.
        """
        other = mode & 0o7
        group = (mode >> 3) & 0o7
        owner = (mode >> 6) & 0o7
        return cls(
            owner_read=bool(owner & 4),
            owner_write=bool(owner & 2),
            owner_execute=bool(owner & 1),
            group_read=bool(group & 4),
            group_write=bool(group & 2),
            group_execute=bool(group & 1),
            other_read=bool(other & 4),
            other_write=bool(other & 2),
            other_execute=bool(other & 1),
        )

    def __str__(self) -> str:
        """Return rwxrwxrwx format string.

        Returns:
            Permission string like 'rwxr-xr--'.
        """
        chars = [
            "r" if self.owner_read else "-",
            "w" if self.owner_write else "-",
            "x" if self.owner_execute else "-",
            "r" if self.group_read else "-",
            "w" if self.group_write else "-",
            "x" if self.group_execute else "-",
            "r" if self.other_read else "-",
            "w" if self.other_write else "-",
            "x" if self.other_execute else "-",
        ]
        return "".join(chars)

    def __repr__(self) -> str:
        """Return a string representation of the permissions."""
        return f"Permissions(0o{self.to_octal():03o}, '{self}')"


class Inode:
    """Filesystem inode storing file metadata and block pointers.

    An inode represents a single filesystem object (file, directory, or
    symlink) and contains all metadata except the name, which is stored
    in the parent directory entry.

    Attributes:
        inode_number: Unique inode identifier.
        inode_type: Type of file (regular, directory, symlink).
        permissions: Unix-style permissions.
        size: File size in bytes.
        uid: Owner user ID.
        gid: Owner group ID.
        link_count: Number of hard links pointing to this inode.
        created_at: Creation timestamp.
        modified_at: Last modification timestamp.
        accessed_at: Last access timestamp.
        direct_blocks: List of up to 12 direct block indices.
        indirect_block: Block index of single indirect block (0 = none).
        double_indirect_block: Block index of double indirect block (0 = none).
        data: Inline data for symlink targets.
    """

    # Struct format for serialization:
    # inode_number(I) inode_type(B) permissions(H) size(Q) uid(I) gid(I)
    # link_count(I) created_at(d) modified_at(d) accessed_at(d)
    # direct_blocks(12I) indirect_block(I) double_indirect_block(I)
    # data_len(H) + data (up to 100 bytes for symlinks)
    _HEADER_FORMAT: str = "<IBHQIIIddd"
    _BLOCKS_FORMAT: str = "<12III"
    _DATA_LEN_FORMAT: str = "<H"

    def __init__(
        self,
        inode_number: int = 0,
        inode_type: InodeType = InodeType.REGULAR,
        permissions: Optional[Permissions] = None,
        size: int = 0,
        uid: int = 0,
        gid: int = 0,
        link_count: int = 1,
        created_at: float = 0.0,
        modified_at: float = 0.0,
        accessed_at: float = 0.0,
        direct_blocks: Optional[list] = None,
        indirect_block: int = 0,
        double_indirect_block: int = 0,
        data: bytes = b"",
    ) -> None:
        """Initialize an inode with the given metadata.

        Args:
            inode_number: Unique inode identifier.
            inode_type: Type of file.
            permissions: File permissions (defaults to 0o644).
            size: File size in bytes.
            uid: Owner user ID.
            gid: Owner group ID.
            link_count: Hard link count.
            created_at: Creation timestamp (0 = now).
            modified_at: Modification timestamp (0 = now).
            accessed_at: Access timestamp (0 = now).
            direct_blocks: List of direct block indices.
            indirect_block: Single indirect block index.
            double_indirect_block: Double indirect block index.
            data: Inline data for symlinks.
        """
        now = time.time()
        self.inode_number: int = inode_number
        self.inode_type: InodeType = inode_type
        self.permissions: Permissions = permissions or Permissions.from_octal(0o644)
        self.size: int = size
        self.uid: int = uid
        self.gid: int = gid
        self.link_count: int = link_count
        self.created_at: float = created_at or now
        self.modified_at: float = modified_at or now
        self.accessed_at: float = accessed_at or now
        self.direct_blocks: list = direct_blocks if direct_blocks is not None else [0] * MAX_DIRECT_BLOCKS
        self.indirect_block: int = indirect_block
        self.double_indirect_block: int = double_indirect_block
        self.data: bytes = data

        # Pad direct_blocks to MAX_DIRECT_BLOCKS
        while len(self.direct_blocks) < MAX_DIRECT_BLOCKS:
            self.direct_blocks.append(0)

    def serialize(self) -> bytes:
        """Serialize the inode to exactly INODE_SIZE bytes.

        Returns:
            Binary representation of the inode, padded to INODE_SIZE.
        """
        header = struct.pack(
            self._HEADER_FORMAT,
            self.inode_number,
            int(self.inode_type),
            self.permissions.to_octal(),
            self.size,
            self.uid,
            self.gid,
            self.link_count,
            self.created_at,
            self.modified_at,
            self.accessed_at,
        )
        blocks = struct.pack(
            self._BLOCKS_FORMAT,
            *self.direct_blocks[:MAX_DIRECT_BLOCKS],
            self.indirect_block,
            self.double_indirect_block,
        )
        inline_data = self.data[:100]
        data_section = struct.pack(self._DATA_LEN_FORMAT, len(inline_data)) + inline_data

        raw = header + blocks + data_section
        # Pad to INODE_SIZE
        result = bytearray(INODE_SIZE)
        result[:len(raw)] = raw
        return bytes(result)

    @classmethod
    def deserialize(cls, data: bytes) -> "Inode":
        """Deserialize an inode from binary data.

        Args:
            data: Binary data of at least INODE_SIZE bytes.

        Returns:
            A new Inode instance.
        """
        offset = 0
        header_size = struct.calcsize(cls._HEADER_FORMAT)
        header = struct.unpack(cls._HEADER_FORMAT, data[offset:offset + header_size])
        offset += header_size

        blocks_size = struct.calcsize(cls._BLOCKS_FORMAT)
        blocks = struct.unpack(cls._BLOCKS_FORMAT, data[offset:offset + blocks_size])
        offset += blocks_size

        data_len_size = struct.calcsize(cls._DATA_LEN_FORMAT)
        data_len = struct.unpack(cls._DATA_LEN_FORMAT, data[offset:offset + data_len_size])[0]
        offset += data_len_size
        inline_data = data[offset:offset + data_len]

        return cls(
            inode_number=header[0],
            inode_type=InodeType(header[1]),
            permissions=Permissions.from_octal(header[2]),
            size=header[3],
            uid=header[4],
            gid=header[5],
            link_count=header[6],
            created_at=header[7],
            modified_at=header[8],
            accessed_at=header[9],
            direct_blocks=list(blocks[:MAX_DIRECT_BLOCKS]),
            indirect_block=blocks[12],
            double_indirect_block=blocks[13],
            data=inline_data,
        )

    def __repr__(self) -> str:
        """Return a string representation of the inode."""
        type_names = {0: "REG", 1: "DIR", 2: "LNK"}
        return (
            f"Inode(#{self.inode_number}, "
            f"{type_names.get(int(self.inode_type), '???')}, "
            f"{self.permissions}, "
            f"size={self.size}, "
            f"links={self.link_count})"
        )
