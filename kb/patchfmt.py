"""Patch formats for the release: IPS and BPS encoders and independent appliers (pure Python, no ROM data inside).

  make_ips(source, target) / apply_ips(source, patch)
  make_bps(source, target, metadata=b"") / apply_bps(source, patch)    (beat/byuu BPS1; verifies all three CRC32s)

IPS: 24-bit offsets, records of at most 0xFFFF bytes, RLE records (size 0) for runs; a record starting at 0x454F46 would read as the
"EOF" marker, so it is started one byte earlier. IPS cannot shrink a file: the target must be at least as long as the source.
BPS: the encoder uses SourceRead (same offset), TargetCopy for long single-byte runs, SourceCopy for any run of >= 16 bytes
found elsewhere in the source (moved original data), and TargetRead for the rest; so a BPS patch carries no 16-byte run of
the source. IPS has only literal records: it carries such runs as literals (`original_runs` measures them).
The appliers are written separately from the encoders (they follow the format spec, not the encoder's choices) so a round
trip is a real check.
"""

import zlib

EOF_OFFSET = 0x454F46
IPS_MAX = 0xFFFF
RUN_MIN = 16        # shortest single-byte run that gets an RLE record / TargetCopy
COPY_MIN = 16       # shortest run found elsewhere in the source that gets a BPS SourceCopy
COPY_CANDIDATES = 16   # source positions tried per key when looking for the longest SourceCopy


class PatchError(Exception):
  """A patch is malformed or does not match its source."""


def crc32(data):
  return zlib.crc32(data) & 0xFFFFFFFF


# ---- shared scanning helpers
def run_length(data, pos, limit=None):
  """Length of the run of identical bytes starting at `pos` (up to `limit` bytes)."""
  end = len(data) if limit is None else min(len(data), pos + limit)
  b = data[pos]
  n = 1
  step = 256
  while pos + n < end:
    chunk = data[pos + n:min(end, pos + n + step)]
    if chunk == bytes([b]) * len(chunk):
      n += len(chunk)
      step = min(step * 2, 1 << 16)
      continue
    n += len(chunk) - len(chunk.lstrip(bytes([b])))
    break
  return n


def equal_length(a, ao, b, bo):
  """Length of the common prefix of a[ao:] and b[bo:]."""
  n, step = 0, 64
  la, lb = len(a) - ao, len(b) - bo
  lim = min(la, lb)
  while n < lim:
    k = min(step, lim - n)
    if a[ao + n:ao + n + k] == b[bo + n:bo + n + k]:
      n += k
      step = min(step * 2, 1 << 16)
      continue
    while a[ao + n] == b[bo + n]:
      n += 1
    break
  return n


def differing_spans(source, target, join=6):
  """[(start, end)] of target regions that differ from the source (or lie past its end); gaps shorter than `join` are merged."""
  spans, i, n = [], 0, len(target)
  common = min(len(source), n)
  while i < common:
    k = equal_length(source, i, target, i)
    i += k
    if i >= common:
      break
    j = i
    while j < common:
      k = equal_length(source, j, target, j)
      if k >= join or j + k >= common:
        break
      j += max(k, 1)
      while j < common and source[j] != target[j]:
        j += 1
    spans.append((i, j))
    i = j
  if n > common:
    if spans and spans[-1][1] == common:
      spans[-1] = (spans[-1][0], n)
    else:
      spans.append((common, n))
  return spans


# ---- IPS encoder
def _ips_records(target, start, end):
  """[(offset, kind, payload)] covering target[start:end]: ('lit', bytes) or ('rle', (length, byte))."""
  out, lit_start, i = [], start, start
  while i < end:
    n = run_length(target, i, end - i)
    if n >= RUN_MIN:
      if lit_start < i:
        out.append((lit_start, "lit", target[lit_start:i]))
      for k in range(0, n, IPS_MAX):
        m = min(IPS_MAX, n - k)
        out.append((i + k, "rle", (m, target[i])))
      i += n
      lit_start = i
    else:
      i += n
  if lit_start < end:
    out.append((lit_start, "lit", target[lit_start:end]))
  recs = []
  for off, kind, pay in out:      # split literals longer than the record limit
    if kind == "lit":
      for k in range(0, len(pay), IPS_MAX):
        recs.append((off + k, "lit", pay[k:k + IPS_MAX]))
    else:
      recs.append((off, kind, pay))
  return recs


def _avoid_eof(target, recs):
  """Make sure no record starts at 0x454F46 (it would read as "EOF"): start it one byte earlier."""
  fixed = []
  for off, kind, pay in recs:
    if off != EOF_OFFSET:
      fixed.append((off, kind, pay))
    elif kind == "lit":
      fixed.append((off - 1, "lit", bytes(target[off - 1:off]) + pay))
    else:
      n, b = pay
      if target[off - 1] == b:
        fixed.append((off - 1, "rle", (n + 1, b)))
      else:
        fixed.append((off - 1, "lit", bytes([target[off - 1], b])))
        if n > 1:
          fixed.append((off + 1, "rle", (n - 1, b)))
  return fixed


def make_ips(source, target):
  """IPS patch turning `source` into `target` (target at least as long, at most 16 MB)."""
  if len(target) < len(source):
    raise PatchError("IPS cannot shrink a file")
  if len(target) > 1 << 24:
    raise PatchError("IPS offsets are 24 bit")
  out = bytearray(b"PATCH")
  for start, end in differing_spans(source, target):
    for off, kind, pay in _avoid_eof(target, _ips_records(target, start, end)):
      if kind == "lit":
        out += off.to_bytes(3, "big") + len(pay).to_bytes(2, "big") + pay
      else:
        out += off.to_bytes(3, "big") + b"\0\0" + pay[0].to_bytes(2, "big") + bytes([pay[1]])
  out += b"EOF"
  return bytes(out)


# ---- IPS applier
def apply_ips(source, patch):
  """The file `patch` makes of `source`; gaps past the old end read as 0x00."""
  if patch[:5] != b"PATCH":
    raise PatchError("not an IPS patch")
  data = bytearray(source)
  p = 5
  while True:
    if patch[p:p + 3] == b"EOF":
      p += 3
      break
    if p + 5 > len(patch):
      raise PatchError("IPS patch is truncated")
    off = int.from_bytes(patch[p:p + 3], "big")
    size = int.from_bytes(patch[p + 3:p + 5], "big")
    p += 5
    if size == 0:
      count = int.from_bytes(patch[p:p + 2], "big")
      chunk = patch[p + 2:p + 3] * count
      if len(chunk) != count:
        raise PatchError("IPS RLE record is truncated")
      p += 3
    else:
      chunk = patch[p:p + size]
      if len(chunk) != size:
        raise PatchError("IPS record is truncated")
      p += size
    if off > len(data):
      data += bytes(off - len(data))
    data[off:off + len(chunk)] = chunk
  if p + 3 == len(patch):        # optional truncate extension
    data = data[:int.from_bytes(patch[p:p + 3], "big")]
  elif p != len(patch):
    raise PatchError("trailing bytes after the IPS EOF marker")
  return bytes(data)


# ---- BPS
def bps_varint(n):
  """BPS variable-length number."""
  out = bytearray()
  while True:
    x = n & 0x7F
    n >>= 7
    if n == 0:
      out.append(x | 0x80)
      return bytes(out)
    out.append(x)
    n -= 1


def _bps_signed(delta):
  return bps_varint((abs(delta) << 1) | (1 if delta < 0 else 0))


def _source_index(source):
  """{COPY_MIN-byte key: [source offsets]} (at most COPY_CANDIDATES each; keys of one repeated byte are left to TargetCopy)."""
  index = {}
  for i in range(len(source) - COPY_MIN + 1):
    key = source[i:i + COPY_MIN]
    lst = index.get(key)
    if lst is None:
      if key.count(key[0]) != COPY_MIN:
        index[key] = [i]
    elif len(lst) < COPY_CANDIDATES:
      lst.append(i)
  return index


def make_bps(source, target, metadata=b""):
  """BPS patch turning `source` into `target`."""
  source, target = bytes(source), bytes(target)
  out = bytearray(b"BPS1") + bps_varint(len(source)) + bps_varint(len(target)) + bps_varint(len(metadata)) + metadata
  lit = bytearray()
  copy_pos = 0        # targetRelativeOffset
  src_pos = 0         # sourceRelativeOffset
  index = _source_index(source)

  def flush():
    if lit:
      out.extend(bps_varint(((len(lit) - 1) << 2) | 1))
      out.extend(lit)
      lit.clear()

  o, n = 0, len(target)
  while o < n:
    same = equal_length(source, o, target, o) if o < len(source) else 0
    if same >= 4:
      flush()
      out.extend(bps_varint(((same - 1) << 2) | 0))
      o += same
      continue
    run = run_length(target, o) if o + 1 < n and target[o] == target[o + 1] else 1
    if run >= RUN_MIN:
      flush()
      out.extend(bps_varint(1))
      out.append(target[o])
      out.extend(bps_varint(((run - 2) << 2) | 3))
      out.extend(_bps_signed(o - copy_pos))
      copy_pos = o + run - 1
      o += run
      continue
    cands = index.get(target[o:o + COPY_MIN]) if o + COPY_MIN <= n else None
    if cands:
      length, at = max((equal_length(source, c, target, o), -c) for c in cands)
      at = -at
      flush()
      out.extend(bps_varint(((length - 1) << 2) | 2))
      out.extend(_bps_signed(at - src_pos))
      src_pos = at + length
      o += length
      continue
    lit.append(target[o])
    o += 1
  flush()
  out.extend(crc32(source).to_bytes(4, "little") + crc32(target).to_bytes(4, "little"))
  out.extend(crc32(bytes(out)).to_bytes(4, "little"))
  return bytes(out)


def apply_bps(source, patch):
  """The file `patch` makes of `source`; raises PatchError unless source, target and patch CRC32s all match."""
  if len(patch) < 19 or patch[:4] != b"BPS1":
    raise PatchError("not a BPS patch")
  if crc32(patch[:-4]) != int.from_bytes(patch[-4:], "little"):
    raise PatchError("patch CRC32 mismatch")
  if crc32(source) != int.from_bytes(patch[-12:-8], "little"):
    raise PatchError("source CRC32 mismatch (wrong input file)")
  pos = [4]
  end = len(patch) - 12

  def num():
    v, shift = 0, 1
    while True:
      if pos[0] >= len(patch):
        raise PatchError("BPS patch is truncated")
      x = patch[pos[0]]
      pos[0] += 1
      v += (x & 0x7F) * shift
      if x & 0x80:
        return v
      shift <<= 7
      v += shift

  src_size, tgt_size, meta = num(), num(), num()
  if src_size != len(source):
    raise PatchError("source size mismatch")
  pos[0] += meta
  target = bytearray()
  src_rel = tgt_rel = 0
  while pos[0] < end:
    v = num()
    mode, length = v & 3, (v >> 2) + 1
    if mode == 0:
      chunk = source[len(target):len(target) + length]
      if len(chunk) != length:
        raise PatchError("SourceRead past the end of the source")
      target += chunk
    elif mode == 1:
      chunk = patch[pos[0]:pos[0] + length]
      if len(chunk) != length or pos[0] + length > end:
        raise PatchError("TargetRead past the end of the patch")
      target += chunk
      pos[0] += length
    else:
      d = num()
      d = -(d >> 1) if d & 1 else d >> 1
      if mode == 2:
        src_rel += d
        if src_rel < 0 or src_rel + length > len(source):
          raise PatchError("SourceCopy out of range")
        target += source[src_rel:src_rel + length]
        src_rel += length
      else:
        tgt_rel += d
        if tgt_rel < 0:
          raise PatchError("TargetCopy out of range")
        for _ in range(length):
          if tgt_rel >= len(target):
            raise PatchError("TargetCopy out of range")
          target.append(target[tgt_rel])
          tgt_rel += 1
  if len(target) != tgt_size:
    raise PatchError("target size mismatch")
  if crc32(bytes(target)) != int.from_bytes(patch[-8:-4], "little"):
    raise PatchError("target CRC32 mismatch")
  return bytes(target)


# ---- what a patch carries
def literals(patch):
  """[(target offset, bytes)] of the data a patch carries itself: IPS literal records, BPS TargetRead payloads."""
  out = []
  if patch[:5] == b"PATCH":
    p = 5
    while patch[p:p + 3] != b"EOF":
      off, size = int.from_bytes(patch[p:p + 3], "big"), int.from_bytes(patch[p + 3:p + 5], "big")
      p += 5
      if size == 0:
        p += 3
      else:
        out.append((off, patch[p:p + size]))
        p += size
    return out
  if patch[:4] != b"BPS1":
    raise PatchError("neither IPS nor BPS")
  pos = [4]

  def num():
    v, shift = 0, 1
    while True:
      x = patch[pos[0]]
      pos[0] += 1
      v += (x & 0x7F) * shift
      if x & 0x80:
        return v
      shift <<= 7
      v += shift

  num(), num()
  pos[0] += num()
  t, end = 0, len(patch) - 12
  while pos[0] < end:
    v = num()
    mode, length = v & 3, (v >> 2) + 1
    if mode == 1:
      out.append((t, patch[pos[0]:pos[0] + length]))
      pos[0] += length
    elif mode >= 2:
      num()
    t += length
  return out


def original_runs(source, patch, min_len=64):
  """[(target offset, length)] of every maximal stretch of the patch's literal data in which each min_len-byte window also
  occurs somewhere in `source`: original bytes the patch would distribute."""
  wins = {source[i:i + min_len] for i in range(len(source) - min_len + 1)}
  runs = []
  for off, data in literals(patch):
    i = 0
    while i <= len(data) - min_len:
      if data[i:i + min_len] in wins:
        j = i
        while j + 1 <= len(data) - min_len and data[j + 1:j + 1 + min_len] in wins:
          j += 1
        runs.append((off + i, j - i + min_len))
        i = j + min_len
      else:
        i += 1
  return runs
