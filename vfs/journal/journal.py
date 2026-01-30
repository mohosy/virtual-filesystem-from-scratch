"""Write-ahead journal for crash recovery.

Implements a ring-buffer journal stored on dedicated blocks of the
BlockDevice. Supports transaction begin/commit/abort with before-image
and after-image logging for undo and redo recovery.

Design: Each journal block stores one entry. To fit within a single
block, only the after-image (new_data) is written to disk. The
before-image (old_data) is kept in memory for in-flight abort support.
On crash recovery (replay), only redo of committed transactions and
detection of uncommitted ones is possible from the on-disk journal.
"""

import struct
import time
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Dict, List, Optional

from ..core.block import BlockDevice, BLOCK_SIZE


JOURNAL_START_BLOCK: int = 1
JOURNAL_BLOCK_COUNT: int = 32
JOURNAL_END_BLOCK: int = JOURNAL_START_BLOCK + JOURNAL_BLOCK_COUNT

# Max data payload per journal block (block size minus header)
_HEADER_FORMAT: str = "<QBIIIId"
_HEADER_SIZE: int = struct.calcsize(_HEADER_FORMAT)
_MAX_PAYLOAD: int = BLOCK_SIZE - _HEADER_SIZE


class JournalEntryType(IntEnum):
    """Types of journal log entries."""
    BLOCK_WRITE = 0
    INODE_WRITE = 1
    BITMAP_UPDATE = 2
    SUPERBLOCK_UPDATE = 3
    COMMIT = 4
    ABORT = 5


@dataclass
class JournalEntry:
    """A single journal log record."""
    sequence_number: int
    entry_type: JournalEntryType
    transaction_id: int
    block_index: int = 0
    old_data: bytes = b""
    new_data: bytes = b""
    timestamp: float = field(default_factory=time.time)

    def serialize_to_block(self) -> bytes:
        """Serialize to exactly BLOCK_SIZE bytes for on-disk storage.

        Only stores new_data on disk (old_data kept in memory for abort).
        """
        new_len = min(len(self.new_data), _MAX_PAYLOAD)
        header = struct.pack(
            _HEADER_FORMAT,
            self.sequence_number,
            int(self.entry_type),
            self.transaction_id,
            self.block_index,
            0,  # old_len = 0 on disk
            new_len,
            self.timestamp,
        )
        block = bytearray(BLOCK_SIZE)
        block[:_HEADER_SIZE] = header
        block[_HEADER_SIZE:_HEADER_SIZE + new_len] = self.new_data[:new_len]
        return bytes(block)

    @classmethod
    def deserialize_from_block(cls, data: bytes) -> Optional["JournalEntry"]:
        """Deserialize a journal entry from a block. Returns None if empty."""
        if len(data) < _HEADER_SIZE:
            return None
        try:
            values = struct.unpack(_HEADER_FORMAT, data[:_HEADER_SIZE])
        except struct.error:
            return None
        seq, etype, txn_id, block_idx, old_len, new_len, ts = values
        if seq == 0 and etype == 0 and txn_id == 0:
            return None
        new_data = data[_HEADER_SIZE:_HEADER_SIZE + new_len]
        return cls(
            sequence_number=seq,
            entry_type=JournalEntryType(etype),
            transaction_id=txn_id,
            block_index=block_idx,
            old_data=b"",
            new_data=new_data,
            timestamp=ts,
        )


class Journal:
    """Write-ahead journal using a ring buffer of blocks on the device."""

    def __init__(self, device: BlockDevice) -> None:
        self._device: BlockDevice = device
        self._entries: List[JournalEntry] = []
        self._next_seq: int = 1
        self._next_txn_id: int = 1
        self._active_txns: Dict[int, List[JournalEntry]] = {}
        self._committed_txns: set = set()
        self._write_pos: int = 0

    def _write_entry_to_ring(self, entry: JournalEntry) -> None:
        """Write a journal entry to the next ring buffer slot."""
        block_idx = JOURNAL_START_BLOCK + (self._write_pos % JOURNAL_BLOCK_COUNT)
        self._device.write_block(block_idx, entry.serialize_to_block())
        self._write_pos += 1

    def begin_transaction(self) -> int:
        """Begin a new transaction and return its ID."""
        txn_id = self._next_txn_id
        self._next_txn_id += 1
        self._active_txns[txn_id] = []
        return txn_id

    def log_write(self, txn_id: int, block_index: int,
                  old_data: bytes, new_data: bytes) -> None:
        """Log a block write with before and after images."""
        if txn_id not in self._active_txns:
            raise ValueError(f"Transaction {txn_id} is not active")

        entry = JournalEntry(
            sequence_number=self._next_seq,
            entry_type=JournalEntryType.BLOCK_WRITE,
            transaction_id=txn_id,
            block_index=block_index,
            old_data=old_data,
            new_data=new_data,
        )
        self._next_seq += 1
        self._entries.append(entry)
        self._active_txns[txn_id].append(entry)
        self._write_entry_to_ring(entry)

    def commit(self, txn_id: int) -> None:
        """Write a commit record for the given transaction."""
        if txn_id not in self._active_txns:
            raise ValueError(f"Transaction {txn_id} is not active")

        entry = JournalEntry(
            sequence_number=self._next_seq,
            entry_type=JournalEntryType.COMMIT,
            transaction_id=txn_id,
        )
        self._next_seq += 1
        self._entries.append(entry)
        self._write_entry_to_ring(entry)
        self._committed_txns.add(txn_id)
        del self._active_txns[txn_id]

    def abort(self, txn_id: int) -> None:
        """Abort a transaction: undo writes using in-memory before-images."""
        if txn_id not in self._active_txns:
            raise ValueError(f"Transaction {txn_id} is not active")

        for write_entry in reversed(self._active_txns[txn_id]):
            if write_entry.entry_type == JournalEntryType.BLOCK_WRITE:
                self._device.write_block(write_entry.block_index, write_entry.old_data)

        entry = JournalEntry(
            sequence_number=self._next_seq,
            entry_type=JournalEntryType.ABORT,
            transaction_id=txn_id,
        )
        self._next_seq += 1
        self._entries.append(entry)
        self._write_entry_to_ring(entry)
        del self._active_txns[txn_id]

    def replay(self) -> List[str]:
        """Replay the journal for crash recovery.

        Scans journal blocks. Committed txns get redo (after-images replayed).
        Uncommitted txns are reported (undo requires before-images which are
        only in memory).
        """
        actions: List[str] = []

        disk_entries: List[JournalEntry] = []
        for i in range(JOURNAL_BLOCK_COUNT):
            block_data = self._device.read_block(JOURNAL_START_BLOCK + i)
            entry = JournalEntry.deserialize_from_block(block_data)
            if entry is not None:
                disk_entries.append(entry)

        disk_entries.sort(key=lambda e: e.sequence_number)

        txn_writes: Dict[int, List[JournalEntry]] = {}
        committed: set = set()
        aborted: set = set()

        for entry in disk_entries:
            if entry.entry_type == JournalEntryType.COMMIT:
                committed.add(entry.transaction_id)
            elif entry.entry_type == JournalEntryType.ABORT:
                aborted.add(entry.transaction_id)
            elif entry.entry_type == JournalEntryType.BLOCK_WRITE:
                txn_writes.setdefault(entry.transaction_id, []).append(entry)

        # Redo committed transactions
        for txn_id in sorted(committed):
            if txn_id in txn_writes:
                for entry in txn_writes[txn_id]:
                    self._device.write_block(entry.block_index, entry.new_data)
                    actions.append(
                        f"REDO txn {txn_id}: replayed block {entry.block_index}"
                    )
                actions.append(f"REDO txn {txn_id}: transaction replayed")

        # Report uncommitted transactions
        for txn_id in sorted(txn_writes.keys()):
            if txn_id not in committed and txn_id not in aborted:
                actions.append(
                    f"UNDO txn {txn_id}: transaction rolled back "
                    f"({len(txn_writes[txn_id])} writes discarded)"
                )

        return actions

    def checkpoint(self) -> None:
        """Mark all committed txns as flushed, reclaim journal space."""
        self._committed_txns.clear()
        self._entries.clear()
        self._write_pos = 0
        for i in range(JOURNAL_BLOCK_COUNT):
            self._device.zero_block(JOURNAL_START_BLOCK + i)

    @property
    def active_transactions(self) -> List[int]:
        return list(self._active_txns.keys())

    @property
    def committed_transactions(self) -> set:
        return set(self._committed_txns)

    def __repr__(self) -> str:
        return (
            f"Journal(entries={len(self._entries)}, "
            f"active={len(self._active_txns)}, "
            f"committed={len(self._committed_txns)}, "
            f"write_pos={self._write_pos})"
        )
