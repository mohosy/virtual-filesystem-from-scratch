"""Directory entry management.

Provides serialization and lookup for directory entries. Each entry
maps a filename to an inode number and file type.
"""

import struct
from typing import Optional

from .inode import InodeType


class DirEntry:
    """A single directory entry mapping a name to an inode.

    Attributes:
        name: Filename (without path separators).
        inode_number: Inode number this entry points to.
        entry_type: Type of the referenced inode.
    """

    def __init__(self, name: str, inode_number: int, entry_type: InodeType) -> None:
        """Initialize a directory entry.

        Args:
            name: Filename.
            inode_number: Target inode number.
            entry_type: File type of the target.
        """
        self.name: str = name
        self.inode_number: int = inode_number
        self.entry_type: InodeType = entry_type

    def __repr__(self) -> str:
        """Return a string representation of the directory entry."""
        return f"DirEntry('{self.name}', inode={self.inode_number}, type={self.entry_type.name})"


class Directory:
    """Directory contents manager.

    Manages a list of directory entries and provides lookup, add,
    remove, and serialization operations.

    Attributes:
        _entries: Internal list of directory entries.
    """

    def __init__(self, entries: Optional[list] = None) -> None:
        """Initialize a directory with optional existing entries.

        Args:
            entries: Initial list of DirEntry objects.
        """
        self._entries: list = entries if entries is not None else []

    def add_entry(self, name: str, inode_num: int, entry_type: InodeType) -> None:
        """Add a new entry to the directory.

        Args:
            name: Filename for the new entry.
            inode_num: Inode number to associate with the name.
            entry_type: File type of the entry.

        Raises:
            FileExistsError: If an entry with the given name already exists.
        """
        if self.lookup(name) is not None:
            raise FileExistsError(f"Entry '{name}' already exists")
        self._entries.append(DirEntry(name, inode_num, entry_type))

    def remove_entry(self, name: str) -> None:
        """Remove an entry by name.

        Args:
            name: Filename to remove.

        Raises:
            FileNotFoundError: If no entry with the given name exists.
        """
        for i, entry in enumerate(self._entries):
            if entry.name == name:
                self._entries.pop(i)
                return
        raise FileNotFoundError(f"Entry '{name}' not found")

    def lookup(self, name: str) -> Optional[DirEntry]:
        """Look up an entry by name.

        Args:
            name: Filename to search for.

        Returns:
            The matching DirEntry, or None if not found.
        """
        for entry in self._entries:
            if entry.name == name:
                return entry
        return None

    def list_entries(self) -> list:
        """Return a copy of all directory entries.

        Returns:
            List of DirEntry objects.
        """
        return list(self._entries)

    def is_empty(self) -> bool:
        """Check if directory contains only . and .. entries.

        Returns:
            True if the directory has no entries beyond . and ..
        """
        for entry in self._entries:
            if entry.name not in (".", ".."):
                return False
        return True

    def serialize(self) -> bytes:
        """Serialize all directory entries to binary format.

        Entry format: 4 bytes name_len + name bytes + 4 bytes inode_num
        + 1 byte type.

        Returns:
            Binary representation of the directory.
        """
        result = bytearray()
        for entry in self._entries:
            name_bytes = entry.name.encode("utf-8")
            result.extend(struct.pack("<I", len(name_bytes)))
            result.extend(name_bytes)
            result.extend(struct.pack("<IB", entry.inode_number, int(entry.entry_type)))
        return bytes(result)

    @classmethod
    def deserialize(cls, data: bytes) -> "Directory":
        """Deserialize directory entries from binary data.

        Args:
            data: Binary data containing serialized directory entries.

        Returns:
            A new Directory instance with the deserialized entries.
        """
        entries = []
        offset = 0
        while offset < len(data):
            if offset + 4 > len(data):
                break
            name_len = struct.unpack("<I", data[offset:offset + 4])[0]
            offset += 4
            if name_len == 0 and offset >= len(data):
                break
            name = data[offset:offset + name_len].decode("utf-8")
            offset += name_len
            if offset + 5 > len(data):
                break
            inode_num, entry_type = struct.unpack("<IB", data[offset:offset + 5])
            offset += 5
            entries.append(DirEntry(name, inode_num, InodeType(entry_type)))
        return cls(entries)

    def __repr__(self) -> str:
        """Return a string representation of the directory."""
        return f"Directory({len(self._entries)} entries)"
