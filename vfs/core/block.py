"""Block device layer.

Simulates a fixed-size block device (disk) using in-memory bytearrays.
Each block is BLOCK_SIZE bytes. Tracks read/write I/O counters for
performance statistics.
"""


BLOCK_SIZE: int = 4096
"""Size of each block in bytes."""


class BlockDevice:
    """Simulated block device with fixed-size blocks.

    Provides a low-level interface for reading and writing fixed-size
    blocks of data, similar to a raw disk device.

    Attributes:
        _num_blocks: Total number of blocks on the device.
        _blocks: In-memory storage for block data.
        _read_count: Number of block reads performed.
        _write_count: Number of block writes performed.
    """

    def __init__(self, num_blocks: int) -> None:
        """Initialize a block device with the given number of blocks.

        Args:
            num_blocks: Total number of blocks to allocate.
        """
        self._num_blocks: int = num_blocks
        self._blocks: list = [bytearray(BLOCK_SIZE) for _ in range(num_blocks)]
        self._read_count: int = 0
        self._write_count: int = 0

    def read_block(self, index: int) -> bytes:
        """Read a block and return its contents as bytes.

        Args:
            index: Block index to read.

        Returns:
            The block data as an immutable bytes object.

        Raises:
            IndexError: If index is out of range.
        """
        if index < 0 or index >= self._num_blocks:
            raise IndexError(f"Block index {index} out of range [0, {self._num_blocks})")
        self._read_count += 1
        return bytes(self._blocks[index])

    def write_block(self, index: int, data: bytes) -> None:
        """Write data to a block. Data is padded or truncated to BLOCK_SIZE.

        Args:
            index: Block index to write.
            data: Data to write (will be padded with zeros or truncated
                  to exactly BLOCK_SIZE bytes).

        Raises:
            IndexError: If index is out of range.
        """
        if index < 0 or index >= self._num_blocks:
            raise IndexError(f"Block index {index} out of range [0, {self._num_blocks})")
        block = bytearray(BLOCK_SIZE)
        block[:len(data)] = data[:BLOCK_SIZE]
        self._blocks[index] = block
        self._write_count += 1

    def zero_block(self, index: int) -> None:
        """Zero out a block.

        Args:
            index: Block index to zero.

        Raises:
            IndexError: If index is out of range.
        """
        if index < 0 or index >= self._num_blocks:
            raise IndexError(f"Block index {index} out of range [0, {self._num_blocks})")
        self._blocks[index] = bytearray(BLOCK_SIZE)
        self._write_count += 1

    @property
    def total_blocks(self) -> int:
        """Return the total number of blocks on the device."""
        return self._num_blocks

    def format(self) -> None:
        """Zero all blocks on the device, resetting read/write counters."""
        for i in range(self._num_blocks):
            self._blocks[i] = bytearray(BLOCK_SIZE)
        self._read_count = 0
        self._write_count = 0

    @property
    def read_count(self) -> int:
        """Return the total number of block reads performed."""
        return self._read_count

    @property
    def write_count(self) -> int:
        """Return the total number of block writes performed."""
        return self._write_count

    def __repr__(self) -> str:
        """Return a string representation of the block device."""
        return (
            f"BlockDevice(blocks={self._num_blocks}, "
            f"block_size={BLOCK_SIZE}, "
            f"reads={self._read_count}, "
            f"writes={self._write_count})"
        )
