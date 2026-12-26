"""Read the same seasonal flag as upstream's nm_BeesmasHandler."""
from concurrent.futures import Future
from threading import Thread
from urllib.request import urlopen


BEESMAS_URL = 'https://raw.githubusercontent.com/NatroTeam/.github/main/data/beesmas.txt'
MAX_FLAG_BYTES = 64


def parse_beesmas_flag(data: bytes) -> bool:
    flag = data.strip(b' \t\r\n')
    if len(data) > MAX_FLAG_BYTES or flag not in (b'0', b'1'):
        raise ValueError('Неверный формат beesmas.txt')
    return flag == b'1'


def start_beesmas_check() -> Future[bool]:
    result = Future()

    def fetch():
        try:
            with urlopen(BEESMAS_URL, timeout=5) as response:
                if response.status != 200:
                    raise OSError(f'HTTP {response.status}')
                active = parse_beesmas_flag(response.read(MAX_FLAG_BYTES + 1))
        except Exception as exc:
            result.set_exception(exc)
        else:
            result.set_result(active)

    # DNS resolution can outlast the socket timeout. Never hold up shutdown.
    Thread(target=fetch, name='natro-beesmas', daemon=True).start()
    return result
