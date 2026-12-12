"""Durable local JSON objects shared by the CLI, scheduler and sidebar."""
from __future__ import annotations

import json
import os
from pathlib import Path
import time


def _decode(data):
    try:
        value = json.loads(data.decode('utf-8-sig'))
    except RecursionError as exc:
        raise ValueError('Radar state exceeds JSON nesting limit') from exc
    if not isinstance(value, dict):
        raise ValueError('Expected an object in the radar state file')
    return value


def _read(path, max_bytes):
    with path.open('rb') as stream:
        if max_bytes is not None and os.fstat(stream.fileno()).st_size > max_bytes:
            raise ValueError('Radar state file exceeds size limit')
        data = stream.read()
    return _decode(data)


def read_json(path, default, *, warnings=None, max_bytes=None):
    """Only a new installation gets the default. Never change files on read."""
    path = Path(path)
    try:
        return _read(path, max_bytes)
    except (ValueError, OSError) as primary_error:
        try:
            value = _read(path.with_name(path.name + '.bak'), max_bytes)
        except FileNotFoundError:
            if isinstance(primary_error, FileNotFoundError):
                return default
            raise primary_error from None
        if warnings is not None:
            warnings.append(f'{path.name} 无法读取，已使用本机备份。')
        return value


def _replace(path, data):
    temp = path.with_name(f'{path.name}.{os.urandom(16).hex()}.tmp')
    try:
        with temp.open('xb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # A reader on Windows can briefly prevent a same-directory rename.
        for attempt in range(4):
            try:
                temp.replace(path)
                return
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(0.025 * (attempt + 1))
    finally:
        temp.unlink(missing_ok=True)


def atomic_json(path, value, *, backup=True):
    """Keep the last readable generation and publish only flushed JSON."""
    if not isinstance(value, dict):
        raise ValueError('Radar state must be an object')
    data = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False).encode('utf-8')
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not backup:
        _replace(path, data)
        return

    backup_path = path.with_name(path.name + '.bak')
    try:
        previous = path.read_bytes()
    except FileNotFoundError:
        previous = None
    if previous is not None:
        try:
            _decode(previous)
        except ValueError:
            # Keep damaged originals for diagnosis, never rotate them into .bak.
            _replace(path.with_name(f'{path.name}.corrupt-{os.urandom(16).hex()}'), previous)
            previous = None
        else:
            _replace(backup_path, previous)

    _replace(path, data)
    if previous is None and not backup_path.exists():
        # Failure to seed a first backup must not report a committed save as failed.
        try:
            _replace(backup_path, data)
        except OSError:
            pass
