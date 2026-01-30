"""Block and inode bitmap allocator.

Provides efficient bit-level tracking of allocated and free resources
using a bytearray-backed bitmap with a next-free hint for fast
sequential allocation.
"""

from typing import Optional


class Bitmap:
    """Bitmap allocator for tracking block or inode usage.

    Each bit represents one resource (block or inode). A set bit (1)
    means the resource is in use; a cleared bit (0) means it is free.

    Attributes:
        _size: Total number of bits in the bitmap.
        _data: Underlying bytearray storage.
        _next_free: Hint index for the next likely free bit.
    """

    def __init__(self, size: int) -> None:
        """Initialize a bitmap with the given number of bits, all free.

        Args:
            size: Total number of bits (resources) to track.
        """
        self._size: int = size
        self._data: bytearray = bytearray((size + 7) // 8)
        self._next_free: int = 0

    def allocate(self) -> int:
        """Find the first free bit, mark it as used, and return its index.

        Uses the _next_free hint for fast sequential allocation. Falls
        back to a full O(n) scan if the hint is stale.

        Returns:
            The index of the newly allocated bit.

        Raises:
            RuntimeError: If no free bits are available.
        """
        # Try from hint first
        start = self._next_free
        for i in range(start, self._size):
            byte_idx, bit_idx = divmod(i, 8)
            if not (self._data[byte_idx] & (1 << bit_idx)):
                self._data[byte_idx] |= (1 << bit_idx)
                self._next_free = i + 1
                return i

        # Wrap around and scan from beginning
        for i in range(0, start):
            byte_idx, bit_idx = divmod(i, 8)
            if not (self._data[byte_idx] & (1 << bit_idx)):
                self._data[byte_idx] |= (1 << bit_idx)
                self._next_free = i + 1
                return i

        raise RuntimeError("Bitmap full: no free bits available")

    def free(self, index: int) -> None:
        """Mark the bit at the given index as free.

        Args:
            index: The bit index to free.

        Raises:
            IndexError: If index is out of range.
            ValueError: If the bit is already free.
        """
        if index < 0 or index >= self._size:
            raise IndexError(f"Bitmap index {index} out of range [0, {self._size})")
        byte_idx, bit_idx = divmod(index, 8)
        if not (self._data[byte_idx] & (1 << bit_idx)):
            raise ValueError(f"Bitmap index {index} is already free")
        self._data[byte_idx] &= ~(1 << bit_idx)
        if index < self._next_free:
            self._next_free = index

    def is_used(self, index: int) -> bool:
        """Check whether the bit at the given index is set (in use).

        Args:
            index: The bit index to check.

        Returns:
            True if the bit is set, False otherwise.

        Raises:
            IndexError: If index is out of range.
        """
        if index < 0 or index >= self._size:
            raise IndexError(f"Bitmap index {index} out of range [0, {self._size})")
        byte_idx, bit_idx = divmod(index, 8)
        return bool(self._data[byte_idx] & (1 << bit_idx))

    def count_free(self) -> int:
        """Return the number of free (unset) bits.

        Returns:
            Count of free bits.
        """
        return self._size - self.count_used()

    def count_used(self) -> int:
        """Return the number of used (set) bits.

        Returns:
            Count of used bits.
        """
        used = 0
        for i in range(self._size):
            byte_idx, bit_idx = divmod(i, 8)
            if self._data[byte_idx] & (1 << bit_idx):
                used += 1
        return used

    def __len__(self) -> int:
        """Return the total number of bits in the bitmap."""
        return self._size

    def __repr__(self) -> str:
        """Return a string representation of the bitmap."""
        return (
            f"Bitmap(size={self._size}, "
            f"used={self.count_used()}, "
            f"free={self.count_free()})"
        )
