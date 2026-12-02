#!/usr/bin/env python3
"""Import M3U IPTV entries into a JSON API."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Iterator
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

IPTV_ORG_CHANNELS = "https://iptv-org.github.io/api/channels.json"
IPTV_ORG_LOGOS = "https://iptv-org.github.io/api/logos.json"


def retry_wait_seconds(error: Exception, attempt: int) -> int:
    """Choose a retry delay, honoring an HTTP Retry-After header when present."""
    if isinstance(error, HTTPError):
        retry_after = error.headers.get("Retry-After") if error.headers else None
        if retry_after:
            try:
                delay = float(retry_after)
            except ValueError:
                try:
                    delay = (parsedate_to_datetime(retry_after) - datetime.now(timezone.utc)).total_seconds()
                except (TypeError, ValueError, OverflowError):
                    delay = 0
            if delay > 0:
                return min(int(delay), 300)
        return min(15 * (2 ** attempt), 120)
    return min(2 ** attempt, 10)


def parse_m3u(text: str) -> list[dict[str, Any]]:
    """Parse an extended M3U playlist into channel records."""
    channels: list[dict[str, Any]] = []
    metadata: dict[str, str] | None = None
    display_name = ""

    for raw_line in text.lstrip("\ufeff").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.upper().startswith("#EXTINF:"):
            info = line[len("#EXTINF:"):]
            # Attribute values in M3U are quoted; parse them without splitting
            # values that contain spaces or commas.
            attrs = {
                key.lower(): value
                for key, value in re.findall(r'([\w-]+)="([^"]*)"', info)
            }
            name = info.rsplit(",", 1)[-1].strip() if "," in info else ""
            metadata = attrs
            display_name = name or attrs.get("tvg-name", "")
            continue
        if line.startswith("#"):
            continue
        if metadata is not None:
            channels.append({
                "name": display_name or metadata.get("tvg-name") or line,
                "url": line,
                "tvg_id": metadata.get("tvg-id", ""),
                "tvg_name": metadata.get("tvg-name", ""),
                "logo": metadata.get("tvg-logo", ""),
                "group": metadata.get("group-title", ""),
            })
            metadata = None
            display_name = ""

    return channels


def read_playlist(source: str, timeout: float, download_to: str, retries: int) -> str:
    source = source.strip()
    # Correct a common copy/paste artifact from chat and Markdown links.
    for prefix in ("http\\://", "https\\://"):
        if source.lower().startswith(prefix):
            source = source.replace("\\", "", 1)
            break
    parsed = urlparse(source)
    if parsed.scheme in ("http", "https"):
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Encoding": "identity",
            "Connection": "keep-alive",
        }
        temporary_path = download_to + ".part"
        os.makedirs(os.path.dirname(os.path.abspath(download_to)), exist_ok=True)
        for attempt in range(retries + 1):
            request = Request(source, headers=headers)
            try:
                total_bytes = 0
                with urlopen(request, timeout=timeout) as response:
                    with open(temporary_path, "wb") as playlist_file:
                        while True:
                            chunk = response.read(1024 * 256)
                            if not chunk:
                                break
                            playlist_file.write(chunk)
                            total_bytes += len(chunk)
                if total_bytes == 0:
                    raise RuntimeError("O servidor retornou uma lista vazia.")
                os.replace(temporary_path, download_to)
                print(f"Lista baixada ({total_bytes:,} bytes) para: {os.path.abspath(download_to)}")
                with open(download_to, "r", encoding="utf-8-sig", errors="replace") as playlist:
                    return playlist.read()
            except HTTPError as error:
                if error.code < 500 and error.code != 429:
                    raise RuntimeError(f"Servidor da lista respondeu HTTP {error.code}.") from error
                last_error: Exception = error
            except (URLError, TimeoutError, OSError) as error:
                last_error = error
            if os.path.exists(temporary_path):
                os.remove(temporary_path)
            if attempt < retries:
                wait_seconds = retry_wait_seconds(last_error, attempt)
                print(f"Download falhou ({last_error}); nova tentativa em {wait_seconds}s...")
                time.sleep(wait_seconds)
        raise RuntimeError(
            f"Não foi possível baixar a lista após {retries + 1} tentativa(s): {last_error}"
        )
    if parsed.scheme and parsed.scheme != "file":
        raise ValueError("A origem deve ser um caminho local ou uma URL HTTP/HTTPS")
    path = parsed.path if parsed.scheme == "file" else source
    with open(path, "r", encoding="utf-8-sig", errors="replace") as playlist:
        return playlist.read()


def fetch_json(url: str, timeout: float) -> Any:
    request = Request(url, headers={"User-Agent": "iptv-json-importer/1.0"})
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def normalize_name(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(char for char in value if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", "", value)


def enrich_channels(channels: list[dict[str, Any]], timeout: float) -> int:
    """Add IPTV-org channel metadata while preserving playlist stream URLs."""
    catalog = fetch_json(IPTV_ORG_CHANNELS, timeout)
    try:
        logos = fetch_json(IPTV_ORG_LOGOS, timeout)
    except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as error:
        print(f"Aviso: catálogo de logos indisponível ({error}); seguindo sem ele.",
              file=sys.stderr)
        logos = []

    by_id: dict[str, dict[str, Any]] = {}
    by_name: dict[str, dict[str, Any] | None] = {}
    for entry in catalog:
        channel_id = str(entry.get("id", ""))
        if channel_id:
            by_id[channel_id.casefold()] = entry
        for candidate in [entry.get("name", ""), *entry.get("alt_names", [])]:
            key = normalize_name(str(candidate))
            if not key:
                continue
            if key in by_name and by_name[key] is not entry:
                by_name[key] = None  # Avoid guessing when names are ambiguous.
            else:
                by_name[key] = entry

    logo_by_id: dict[str, str] = {}
    for logo in logos:
        channel_id = str(logo.get("channel", ""))
        logo_url = str(logo.get("url", ""))
        if channel_id and logo_url and logo.get("in_use") is True:
            logo_by_id.setdefault(channel_id, logo_url)

    matched = 0
    for channel in channels:
        candidates = [
            by_id.get(str(channel.get("tvg_id", "")).casefold()),
            by_name.get(normalize_name(str(channel.get("tvg_name", "")))),
            by_name.get(normalize_name(str(channel.get("name", "")))),
        ]
        match = next((candidate for candidate in candidates if candidate is not None), None)
        if match is None:
            continue

        matched += 1
        channel_id = str(match.get("id", ""))
        channel["iptv_org"] = {
            "id": channel_id,
            "name": match.get("name"),
            "country": match.get("country"),
            "categories": match.get("categories", []),
            "network": match.get("network"),
        }
        # Keep a logo already supplied by the user's playlist.
        if not channel.get("logo") and channel_id in logo_by_id:
            channel["logo"] = logo_by_id[channel_id]
    return matched


def batches(items: list[dict[str, Any]], size: int) -> Iterator[list[dict[str, Any]]]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


def send_batch(api_url: str, items: list[dict[str, Any]], token: str | None,
               timeout: float, retries: int) -> None:
    body = json.dumps(items, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    for attempt in range(retries + 1):
        request = Request(api_url, data=body, headers=headers, method="POST")
        try:
            with urlopen(request, timeout=timeout) as response:
                if not 200 <= response.status < 300:
                    raise RuntimeError(f"API respondeu HTTP {response.status}")
                return
        except HTTPError as error:
            detail = error.read(1000).decode("utf-8", errors="replace")
            if error.code < 500 and error.code != 429:
                raise RuntimeError(f"API respondeu HTTP {error.code}: {detail}") from error
            last_error: Exception = RuntimeError(f"API respondeu HTTP {error.code}: {detail}")
        except (URLError, TimeoutError) as error:
            last_error = error
        if attempt < retries:
            time.sleep(min(2 ** attempt, 10))
    raise RuntimeError(f"Falha ao enviar lote após {retries + 1} tentativa(s): {last_error}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Lê uma lista M3U e envia seus canais para uma API JSON."
    )
    parser.add_argument("--input", default=os.getenv("IPTV_INPUT"),
                        help="Arquivo M3U ou URL. Se omitido, o programa pergunta.")
    parser.add_argument("--download-to", default="lista.m3u",
                        help="Onde salvar a lista quando a origem for uma URL (padrão: lista.m3u).")
    parser.add_argument("--json-output", default="canais.json",
                        help="Arquivo JSON com os canais extraídos (padrão: canais.json).")
    parser.add_argument("--no-enrich", action="store_true",
                        help="Não consulta o catálogo de metadados IPTV-org.")
    parser.add_argument("--api-url", default=os.getenv("IPTV_API_URL"),
                        help="Endpoint que recebe POST JSON (ou IPTV_API_URL).")
    parser.add_argument("--token", default=os.getenv("IPTV_API_TOKEN"),
                        help="Token Bearer (ou IPTV_API_TOKEN).")
    parser.add_argument("--batch-size", type=int, default=100,
                        help="Quantidade de canais por requisição (padrão: 100).")
    parser.add_argument("--timeout", type=float, default=90,
                        help="Timeout por conexão em segundos (padrão: 90).")
    parser.add_argument("--retries", type=int, default=2,
                        help="Tentativas extras para erros temporários (padrão: 2).")
    parser.add_argument("--dry-run", action="store_true",
                        help="Mostra uma prévia sem enviar à API.")
    parser.add_argument("--quiet", action="store_true",
                        help="Não imprime a prévia dos canais (evita URLs nos logs).")
    args = parser.parse_args()

    if args.batch_size < 1 or args.timeout <= 0 or args.retries < 0:
        parser.error("batch-size deve ser positivo, timeout maior que zero e retries não negativo")

    try:
        source = args.input or input("Informe a URL da lista M3U (ou caminho do arquivo): ").strip()
        if not source:
            print("Nenhuma origem informada.", file=sys.stderr)
            return 2
        playlist_text = read_playlist(source, args.timeout, args.download_to, args.retries)
        channels = parse_m3u(playlist_text)
        if not channels:
            print("Nenhum canal encontrado na lista.", file=sys.stderr)
            return 1
        if not args.no_enrich:
            try:
                matched = enrich_channels(channels, args.timeout)
                print(f"Metadados IPTV-org encontrados para {matched}/{len(channels)} canais.")
            except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as error:
                print(f"Aviso: não foi possível consultar o IPTV-org ({error}); "
                      "os dados da M3U serão mantidos.", file=sys.stderr)
        with open(args.json_output, "w", encoding="utf-8") as json_file:
            json.dump(channels, json_file, ensure_ascii=False, indent=2)
            json_file.write("\n")

        print(f"\n{len(channels)} canais extraídos.")
        print(f"Dados em JSON salvos em: {os.path.abspath(args.json_output)}")
        if not args.quiet:
            print("Prévia dos primeiros canais:")
            print(json.dumps(channels[:5], ensure_ascii=False, indent=2))

        if args.dry_run:
            print("Modo de prévia: nenhum dado enviado à API.")
            return 0

        if not args.api_url:
            print("Nenhuma API configurada; use --api-url para enviar os canais.")
            return 0

        chunks = list(batches(channels, args.batch_size))
        for index, chunk in enumerate(chunks, start=1):
            send_batch(args.api_url, chunk, args.token, args.timeout, args.retries)
            print(f"Lote {index}/{len(chunks)} enviado ({len(chunk)} canais).")
        print(f"Importação concluída: {len(channels)} canais enviados.")
        return 0
    except (OSError, ValueError, RuntimeError, URLError) as error:
        print(f"Erro: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
