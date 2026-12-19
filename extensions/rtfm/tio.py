# extensions/rtfm/tio.py

from __future__ import annotations

import zlib
from functools import partial

import aiohttp

to_bytes = partial(bytes, encoding="utf-8")
HTTP_OK = 200


def _to_tio_string(couple):
    name, obj = couple[0], couple[1]
    if not obj:
        return b""
    if isinstance(obj, list):
        content = [f"V{name}", str(len(obj)), *obj]
        return to_bytes("\x00".join(content) + "\x00")
    return to_bytes(f"F{name}\x00{len(to_bytes(obj))}\x00{obj}\x00")


class Tio:
    backend = "https://tio.run/cgi-bin/run/api/"

    def __init__(
        self,
        *,
        aiohttp_session: aiohttp.ClientSession,
        language: str,
        code: str,
        inputs: str = "",
        compiler_flags: list[str] | None = None,
        command_line_options: list[str] | None = None,
        args: list[str] | None = None,
    ) -> None:
        self.aiohttp_session = aiohttp_session

        strings = {
            "lang": [language],
            ".code.tio": code,
            ".input.tio": inputs,
            "TIO_CFLAGS": compiler_flags or [],
            "TIO_OPTIONS": command_line_options or [],
            "args": args or [],
        }

        # This returns a DEFLATE-compressed bytestring, which is what the API requires
        self.request = zlib.compress(b"".join(map(_to_tio_string, strings.items())) + b"R", 9)[2:-4]

    async def send(self) -> str | None:
        client_session = self.aiohttp_session
        res = await client_session.post(self.backend, data=self.request)
        if res.status != HTTP_OK:
            msg = f"Failed to get response from TIO: {res.status}"
            raise aiohttp.ClientError(msg)

        data = await res.read()
        data = data.decode("utf-8")
        return data.replace(data[:16], "")  # remove token
