"""Peek inside archives from the few bytes already fetched.

RAR keeps its file headers at the front of the first volume, so part 1 is
enough to list what an archive contains. ZIP and 7z keep their directory at
the end, so the last part is enough once its file offset is known (``=ypart``
gives it). Everything here works on partial data: parsing stops at the first
structure that runs past the buffer instead of failing.
"""
import struct

try:
    import lzma
except ImportError:  # a Python built without liblzma cannot read 7z headers
    lzma = None

RAR4_MAGIC = b"Rar!\x1a\x07\x00"
RAR5_MAGIC = b"Rar!\x1a\x07\x01\x00"
ZIP_MAGIC = b"PK\x03\x04"
ZIP_EOCD = b"PK\x05\x06"
ZIP64_EOCD = b"PK\x06\x06"
ZIP64_LOCATOR = b"PK\x06\x07"
ZIP_CENTRAL = b"PK\x01\x02"
SEVENZIP_MAGIC = b"7z\xbc\xaf\x27\x1c"
SEVENZIP_AES = b"\x06\xf1\x07\x01"  # AES-256-SHA256, used for encrypted headers

LZMA_ERROR = lzma.LZMAError if lzma is not None else ValueError

MAX_ENTRIES = 500
# Caps for untrusted 7z header fields: a header is tiny compared to the
# payload, so anything huge is a malformed or malicious archive.
MAX_HEADER = 16 * 1024 * 1024
MAX_HEADER_FOLDERS = 256
MAX_FOLDER_CODERS = 32
MAX_FOLDER_STREAMS = 64
MAX_PACK_STREAMS = 4096


def _text(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp437", "replace")
    return text.replace("\x00", "").strip()


def _entry(name, size, packed=0, directory=False, encrypted=False):
    return {
        "name": name, "size": size, "packed": packed,
        "directory": directory, "encrypted": encrypted,
    }


def _result(kind, entries, truncated=False, encrypted_headers=False):
    return {
        "kind": kind, "entries": entries, "truncated": truncated,
        "encrypted_headers": encrypted_headers,
    }


# --------------------------------------------------------------------------
# RAR: the file headers sit at the front of volume 1
# --------------------------------------------------------------------------
def _rar4_entries(data, limit):
    entries = []
    position = len(RAR4_MAGIC)
    truncated = encrypted = False
    while len(entries) < limit:
        if position + 7 > len(data):
            truncated = position < len(data)
            break
        _crc, block_type, flags, size = struct.unpack_from("<HBHH", data, position)
        body = position + 7
        header_size = size
        if flags & 0x8000:  # ADD_SIZE: the header is larger than 64 KiB
            if body + 4 > len(data):
                truncated = True
                break
            header_size += struct.unpack_from("<I", data, body)[0]
            body += 4
        if header_size < 7:
            break
        end = position + header_size
        if block_type == 0x73 and flags & 0x0080:
            encrypted = True  # MHD_PASSWORD: nothing after this is readable
            break
        if end > len(data):
            truncated = True
            break
        if block_type == 0x74:  # file header
            if body + 25 > len(data):
                truncated = True
                break
            pack_size, unpack_size = struct.unpack_from("<II", data, body)
            host_os = data[body + 8]
            name_size = struct.unpack_from("<H", data, body + 19)[0]
            attributes = struct.unpack_from("<I", data, body + 21)[0]
            name_at = body + 25
            if flags & 0x0100:  # LHD_LARGE: 64-bit sizes before the name
                if name_at + 8 > len(data):
                    truncated = True
                    break
                high_pack, high_unpack = struct.unpack_from("<II", data, name_at)
                pack_size |= high_pack << 32
                unpack_size |= high_unpack << 32
                name_at += 8
            name_end = name_at + name_size
            if name_end > len(data):
                truncated = True
                break
            directory = bool(attributes & 0x10) or (
                host_os == 3 and attributes & 0o170000 == 0o040000
            )
            entries.append(_entry(
                _text(data[name_at:name_end]), unpack_size, pack_size,
                directory=directory, encrypted=bool(flags & 0x0004),
            ))
            if flags & 0x0002:  # LHD_SPLIT_AFTER: the data continues in part 2
                truncated = True
                break
            position = end + pack_size
            if position > len(data):
                truncated = True
                break
        else:
            position = end
    return _result("RAR", entries, truncated, encrypted)


def _vint(data, position):
    value = 0
    shift = 0
    while position < len(data) and shift < 64:
        byte = data[position]
        position += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, position
        shift += 7
    raise ValueError("truncated integer")


def _rar5_entries(data, limit):
    entries = []
    position = len(RAR5_MAGIC)
    truncated = encrypted = False
    while len(entries) < limit:
        if position + 4 > len(data):
            truncated = position < len(data)
            break
        try:
            header_size, cursor = _vint(data, position + 4)
        except ValueError:
            truncated = True
            break
        # Header size counts from the type field (the size vint is outside it).
        header_end = cursor + header_size
        if header_end > len(data):
            truncated = True
            break
        try:
            header_type, cursor = _vint(data, cursor)
            flags, cursor = _vint(data, cursor)
            extra_size = data_size = 0
            if flags & 0x0001:
                extra_size, cursor = _vint(data, cursor)
            if flags & 0x0002:
                data_size, cursor = _vint(data, cursor)
        except ValueError:
            truncated = True
            break
        if header_type == 4:  # encryption header: everything after is locked
            encrypted = True
            break
        if header_type == 2:  # file header
            try:
                file_flags, cursor = _vint(data, cursor)
                unpacked, cursor = _vint(data, cursor)
                _attributes, cursor = _vint(data, cursor)
                if file_flags & 0x0002:  # mtime
                    _mtime, cursor = _vint(data, cursor)
                if file_flags & 0x0004:  # crc32
                    cursor += 4
                _compression, cursor = _vint(data, cursor)
                _host_os, cursor = _vint(data, cursor)
                name_len, cursor = _vint(data, cursor)
            except ValueError:
                truncated = True
                break
            if cursor + name_len > header_end:
                truncated = True
                break
            name = _text(data[cursor:cursor + name_len])
            file_encrypted = False
            extra_at = header_end - extra_size
            while extra_at + 1 < header_end:
                try:
                    record_size, after_size = _vint(data, extra_at)
                    record_type, after_type = _vint(data, after_size)
                except ValueError:
                    break
                record_end = after_size + record_size
                if record_end > header_end:
                    break
                if record_type == 1:  # file encryption record
                    file_encrypted = True
                extra_at = record_end
            entries.append(_entry(
                name, unpacked, data_size,
                directory=bool(file_flags & 0x0001), encrypted=file_encrypted,
            ))
        position = header_end + data_size
        if position > len(data):
            truncated = True
            break
    return _result("RAR", entries, truncated, encrypted)


# --------------------------------------------------------------------------
# ZIP: the central directory sits at the end
# --------------------------------------------------------------------------
def _zip64_sizes(data, position, end, need_unpacked, need_packed):
    while position + 4 <= end:
        tag, size = struct.unpack_from("<HH", data, position)
        body = position + 4
        if body + size > end:
            break
        if tag == 0x0001:
            values = []
            cursor = body
            while cursor + 8 <= body + size:
                values.append(struct.unpack_from("<Q", data, cursor)[0])
                cursor += 8
            unpacked = values.pop(0) if need_unpacked and values else None
            packed = values.pop(0) if need_packed and values else None
            return unpacked, packed
        position = body + size
    return None, None


def _zip_entries(data, base_offset, limit):
    eocd = data.rfind(ZIP_EOCD, max(0, len(data) - 65557))
    if eocd < 0 or eocd + 22 > len(data):
        return _result("ZIP", [], truncated=True)
    (_sig, _disk, _cd_disk, _entries_disk, entries_total, cd_size,
     cd_offset, comment_len) = struct.unpack_from("<4sHHHHIIH", data, eocd)
    truncated = eocd + 22 + comment_len > len(data)
    if entries_total == 0xFFFF or cd_offset == 0xFFFFFFFF or cd_size == 0xFFFFFFFF:
        locator = eocd - 20
        if locator >= 0 and data[locator:locator + 4] == ZIP64_LOCATOR:
            _sig, _disk, zip64_offset, _disks = struct.unpack_from("<4sIQI", data, locator)
            zip64_at = zip64_offset - base_offset
            if (0 <= zip64_at and zip64_at + 56 <= len(data)
                    and data[zip64_at:zip64_at + 4] == ZIP64_EOCD):
                entries_total, cd_size, cd_offset = struct.unpack_from(
                    "<QQQ", data, zip64_at + 32
                )
            else:
                truncated = True
    position = cd_offset - base_offset
    if position < 0 or position > len(data):
        return _result("ZIP", [], truncated=True)
    end = position + cd_size
    entries = []
    while len(entries) < limit and position + 46 <= len(data) and position < end:
        if data[position:position + 4] != ZIP_CENTRAL:
            truncated = True
            break
        fields = struct.unpack_from("<4sHHHHHHIIIHHHHHII", data, position)
        flags = fields[3]
        compressed, uncompressed = fields[8], fields[9]
        name_len, extra_len, entry_comment = fields[10], fields[11], fields[12]
        name_at = position + 46
        name_end = name_at + name_len
        if name_end > len(data):
            truncated = True
            break
        name = _text(data[name_at:name_end])
        extra_end = name_end + extra_len
        if 0xFFFFFFFF in (compressed, uncompressed):
            unpacked64, packed64 = _zip64_sizes(
                data, name_end, extra_end,
                uncompressed == 0xFFFFFFFF, compressed == 0xFFFFFFFF,
            )
            uncompressed = unpacked64 if unpacked64 is not None else uncompressed
            compressed = packed64 if packed64 is not None else compressed
        entries.append(_entry(
            name, uncompressed, compressed,
            directory=name.endswith("/"), encrypted=bool(flags & 0x0001),
        ))
        position = extra_end + entry_comment
    if position < end:
        truncated = True
    return _result("ZIP", entries, truncated)


# --------------------------------------------------------------------------
# 7z: the header sits at the end, located from the start header
# --------------------------------------------------------------------------
def _sevenzip_number(data, position):
    first = data[position]
    position += 1
    mask = 0x80
    value = 0
    for index in range(8):
        if not first & mask:
            return value | ((first & (mask - 1)) << (8 * index)), position
        value |= data[position] << (8 * index)
        position += 1
        mask >>= 1
    return value, position


def _sevenzip_bits(data, position, count):
    values = []
    byte = 0
    for index in range(count):
        if index % 8 == 0:
            byte = data[position]
            position += 1
        values.append(bool(byte & 0x80))
        byte = (byte << 1) & 0xFF
    return values, position


def _sevenzip_digests(data, position, count):
    all_defined = data[position]
    position += 1
    if all_defined:
        return position + 4 * count
    defined, position = _sevenzip_bits(data, position, count)
    return position + 4 * sum(defined)


def _sevenzip_folder(data, position):
    coders, position = _sevenzip_number(data, position)
    if coders > MAX_FOLDER_CODERS:
        raise ValueError("too many coders")
    folder = {"coders": [], "in_streams": 0, "out_streams": 0, "packed": []}
    for _ in range(coders):
        flags = data[position]
        position += 1
        method = data[position:position + (flags & 0x0F)]
        position += flags & 0x0F
        in_streams = out_streams = 1
        if flags & 0x10:
            in_streams, position = _sevenzip_number(data, position)
            out_streams, position = _sevenzip_number(data, position)
            if in_streams > MAX_FOLDER_STREAMS or out_streams > MAX_FOLDER_STREAMS:
                raise ValueError("too many streams")
        properties = b""
        if flags & 0x20:
            size, position = _sevenzip_number(data, position)
            properties = data[position:position + size]
            position += size
        folder["coders"].append({
            "method": method, "properties": properties,
            "in": in_streams, "out": out_streams,
        })
        folder["in_streams"] += in_streams
        folder["out_streams"] += out_streams
    for _ in range(folder["out_streams"] - 1):  # bind pairs
        _in, position = _sevenzip_number(data, position)
        _out, position = _sevenzip_number(data, position)
    for _ in range(folder["in_streams"] - (folder["out_streams"] - 1)):
        index, position = _sevenzip_number(data, position)
        folder["packed"].append(index)
    return folder, position


def _sevenzip_streams_info(data, position):
    info = {"pack_pos": 0, "pack_sizes": [], "folders": [], "unpack_sizes": []}
    while position < len(data):
        prop = data[position]
        position += 1
        if prop == 0x00:  # End
            break
        if prop == 0x06:  # PackInfo
            info["pack_pos"], position = _sevenzip_number(data, position)
            count, position = _sevenzip_number(data, position)
            if count > MAX_PACK_STREAMS:
                raise ValueError("too many packed streams")
            while data[position] != 0x00:
                sub = data[position]
                position += 1
                if sub == 0x09:  # Size
                    for _ in range(count):
                        size, position = _sevenzip_number(data, position)
                        info["pack_sizes"].append(size)
                elif sub == 0x0A:  # CRC
                    position = _sevenzip_digests(data, position, count)
                else:
                    raise ValueError("unknown PackInfo property")
            position += 1
        elif prop == 0x07:  # UnpackInfo
            if data[position] != 0x0B:  # Folder
                raise ValueError("expected Folder")
            position += 1
            folders, position = _sevenzip_number(data, position)
            if folders > MAX_HEADER_FOLDERS:
                raise ValueError("too many folders")
            if data[position]:
                raise ValueError("external folders are not supported")
            position += 1
            for _ in range(folders):
                folder, position = _sevenzip_folder(data, position)
                info["folders"].append(folder)
            while data[position] != 0x00:
                sub = data[position]
                position += 1
                if sub == 0x0C:  # CodersUnpackSize
                    for folder in info["folders"]:
                        for _ in range(folder["out_streams"]):
                            size, position = _sevenzip_number(data, position)
                            info["unpack_sizes"].append(size)
                elif sub == 0x0A:  # CRC
                    position = _sevenzip_digests(data, position, len(info["folders"]))
                else:
                    raise ValueError("unknown UnpackInfo property")
            position += 1
        elif prop == 0x08:  # SubStreamsInfo
            counts = [1] * len(info["folders"])
            while data[position] != 0x00:
                sub = data[position]
                position += 1
                if sub == 0x0D:  # NumUnpackStream
                    for index in range(len(info["folders"])):
                        counts[index], position = _sevenzip_number(data, position)
                elif sub == 0x09:  # Size
                    for count in counts:
                        for _ in range(max(0, count - 1)):
                            _size, position = _sevenzip_number(data, position)
                elif sub == 0x0A:  # CRC
                    position = _sevenzip_digests(
                        data, position, sum(counts) - len(info["folders"])
                    )
                else:
                    raise ValueError("unknown SubStreamsInfo property")
            position += 1
        else:
            raise ValueError("unknown StreamsInfo property")
    return info, position


def sevenzip_header_encrypted(next_header):
    """Whether a 7z next header is encrypted (an AES coder in its folder)."""
    if not next_header or next_header[:1] != b"\x17":  # not kEncodedHeader
        return False
    try:
        info, _end = _sevenzip_streams_info(next_header, 1)
    except (ValueError, IndexError, struct.error):
        return False
    return any(
        coder["method"] == SEVENZIP_AES
        for folder in info["folders"]
        for coder in folder["coders"]
    )


def _sevenzip_decoded_header(data, position):
    if lzma is None:
        raise ValueError("this Python has no lzma module")
    info, _end = _sevenzip_streams_info(data, position + 1)  # skip kEncodedHeader
    folder = info["folders"][0]
    if len(folder["coders"]) != 1:
        raise ValueError("unsupported encoded header")
    coder = folder["coders"][0]
    if coder["method"] != b"\x03\x01\x01" or len(coder["properties"]) != 5:
        raise ValueError("unsupported encoded header coder")
    props = coder["properties"]
    value = props[0]
    if value >= 9 * 5 * 5:
        raise ValueError("bad LZMA properties")
    lc = value % 9
    value //= 9
    lp = value % 5
    pb = value // 5
    filters = [{
        "id": lzma.FILTER_LZMA1,
        "dict_size": struct.unpack_from("<I", props, 1)[0],
        "lc": lc, "lp": lp, "pb": pb,
    }]
    packed_at = 32 + info["pack_pos"]
    packed = data[packed_at:packed_at + info["pack_sizes"][0]]
    unpacked = info["unpack_sizes"][0]
    if unpacked <= 0 or unpacked > MAX_HEADER:
        raise ValueError("the encoded header is too large")
    decompressor = lzma.LZMADecompressor(format=lzma.FORMAT_RAW, filters=filters)
    return decompressor.decompress(packed, max_length=unpacked)


def _sevenzip_names(header, position):
    count, position = _sevenzip_number(header, position)
    names = []
    while position < len(header):
        prop = header[position]
        position += 1
        if prop == 0x00:  # End
            break
        size, position = _sevenzip_number(header, position)
        if prop == 0x11:  # Name
            external = header[position]
            position += 1
            if not external:
                raw = header[position:position + size - 1]
                text = raw.decode("utf-16-le", "replace")
                names = [name for name in text.split("\x00") if name]
            position += size - 1
        else:
            position += size
    return names[:count] if count else names


def _sevenzip_entries(data, limit):
    if len(data) < 32:
        return _result("7z", [], truncated=True)
    next_offset, next_size = struct.unpack_from("<QQ", data, 12)
    header_at = 32 + next_offset
    header_end = header_at + next_size
    if header_at < 32 or header_end > len(data):
        return _result("7z", [], truncated=True)
    header = data[header_at:header_end]
    truncated = False
    encrypted = False
    names = []
    try:
        if header[:1] == b"\x17":  # kEncodedHeader
            encrypted = sevenzip_header_encrypted(header)
            header = _sevenzip_decoded_header(data, header_at)
        if not header or header[0] != 0x01:  # kHeader
            truncated = True
        else:
            position = 1
            while position < len(header):
                prop = header[position]
                position += 1
                if prop == 0x00:
                    break
                if prop == 0x02:  # kArchiveInfo
                    size, position = _sevenzip_number(header, position)
                    position += size
                elif prop == 0x04:  # kMainStreamsInfo
                    _info, position = _sevenzip_streams_info(header, position)
                elif prop == 0x05:  # kFilesInfo
                    names = _sevenzip_names(header, position)
                    break
                else:
                    break
    except (ValueError, IndexError, LZMA_ERROR, struct.error):
        truncated = True
        names = []
    entries = [
        _entry(name, 0, directory=name.endswith("/")) for name in names[:limit]
    ]
    return _result("7z", entries, truncated, encrypted)


# --------------------------------------------------------------------------
# Dispatch
# --------------------------------------------------------------------------
def archive_entries(data, base_offset=0, limit=MAX_ENTRIES):
    """List an archive's files from partial article data.

    RAR is read from the front of volume 1. ZIP and 7z are read from the end,
    so pass ``base_offset`` - the file offset of ``data[0]``, which a yEnc
    ``=ypart begin=`` gives - when the buffer is a tail article. Returns
    {"kind": "", "entries": [], "truncated": False} for non-archives.
    """
    data = data or b""
    if data.startswith(RAR4_MAGIC):
        return _rar4_entries(data, limit)
    if data.startswith(RAR5_MAGIC):
        return _rar5_entries(data, limit)
    if data.startswith(SEVENZIP_MAGIC):
        return _sevenzip_entries(data, limit)
    if data.startswith(ZIP_MAGIC) or data.rfind(
        ZIP_EOCD, max(0, len(data) - 65557)
    ) >= 0:
        return _zip_entries(data, base_offset, limit)
    return _result("", [], truncated=False)
