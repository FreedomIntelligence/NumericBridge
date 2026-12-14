"""Expose the public NumericBridge search index as a read-only MCP tool."""

import argparse
import json
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp import types
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field, StringConstraints

from tools.community_search import load_index, search


DEFAULT_INDEX = Path(__file__).resolve().parent / 'site' / 'data' / 'search-index.json'
LOOPBACK_HOSTS = ('127.0.0.1', 'localhost', '::1')
LookupText = Annotated[str, StringConstraints(strict=True, strip_whitespace=True,
                                              min_length=1, max_length=1000)]
PageSize = Annotated[int, Field(strict=True, ge=1, le=100)]
PageOffset = Annotated[int, Field(strict=True, ge=0, le=100000)]
RelatedLimit = Annotated[int, Field(strict=True, ge=0, le=20)]
DefectLimit = Annotated[int, Field(strict=True, ge=0, le=30)]


class _UpstreamMapCache:
    """Read-only, mtime-cached loader for upstream.json + public-pr-status.json."""

    def __init__(self, catalog_path: Path | None, status_path: Path | None):
        self._catalog_path = catalog_path
        self._status_path = status_path
        self._sig: tuple[int | None, int | None] | None = None
        self._by_case: dict[str, list[dict[str, Any]]] = {}

    @staticmethod
    def _mtime(path: Path | None) -> int | None:
        if not path:
            return None
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return None

    def load(self) -> dict[str, list[dict[str, Any]]]:
        if not self._catalog_path:
            return {}
        sig = (self._mtime(self._catalog_path), self._mtime(self._status_path))
        if sig == self._sig:
            return self._by_case
        self._sig = sig
        if sig[0] is None:
            self._by_case = {}
            return self._by_case
        try:
            upstream_doc = json.loads(self._catalog_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return self._by_case
        status_by_url: dict[str, str] = {}
        if self._status_path and sig[1] is not None:
            try:
                status_doc = json.loads(self._status_path.read_text(encoding='utf-8'))
                prs = status_doc.get('pull_requests') or {}
                if isinstance(prs, dict):
                    for url, info in prs.items():
                        if isinstance(info, dict) and isinstance(info.get('state'), str):
                            status_by_url[url.lower()] = info['state']
            except (OSError, ValueError):
                pass
        by_case: dict[str, list[dict[str, Any]]] = {}
        for row in upstream_doc.get('contributions') or []:
            if not isinstance(row, dict):
                continue
            cid = row.get('case_id')
            url = (row.get('url') or '').strip()
            if not cid or not url:
                continue
            raw_title = row.get('title')
            title = raw_title.get('en') or raw_title.get('zh') if isinstance(raw_title, dict) else raw_title
            by_case.setdefault(cid, []).append(dict(
                url=url,
                repository=row.get('repository'),
                project=row.get('project'),
                number=row.get('number'),
                title=title,
                state=status_by_url.get(url.lower(), 'unknown'),
            ))
        self._by_case = by_case
        return self._by_case


def create_server(
    index_path: Path = DEFAULT_INDEX,
    *,
    index_sha256: str | None = None,
    upstream_catalog: Path | None = None,
    upstream_status: Path | None = None,
) -> MCPServer:
    """Load one reviewed snapshot at startup; tool callers cannot select its source."""
    server = MCPServer('numericbridge-community', version='1.0.0', subscriptions=False,
                       instructions='Search public NumericBridge precision evaluations and repair evidence.')
    register_search(server, index_path, index_sha256=index_sha256,
                    upstream_catalog=upstream_catalog, upstream_status=upstream_status)
    return server


def register_search(
    server: MCPServer,
    index_path: Path,
    *,
    index_sha256: str | None = None,
    upstream_catalog: Path | None = None,
    upstream_status: Path | None = None,
) -> None:
    index, receipt = load_index(index_path, index_sha256)
    index_identity = {key: receipt[key] for key in ('index_sha256', 'bytes')}
    index_identity['transport'] = 'mcp'
    upstream_cache = _UpstreamMapCache(upstream_catalog, upstream_status)

    @server.tool(
        title='Search NumericBridge community',
        annotations=types.ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                                          idempotentHint=True, openWorldHint=False),
        structured_output=True,
    )
    def search_community(
        hardware: LookupText,
        model: LookupText,
        library: LookupText,
        task: Literal['inference', 'sft', 'rl', 'diffusion', 'diffusion-train'],
        version: LookupText | None = None,
        model_size: LookupText | None = None,
        query: LookupText | None = None,
        limit: PageSize = 20,
        offset: PageOffset = 0,
        related_limit: RelatedLimit = 5,
        defect_limit: DefectLimit = 10,
        allow_alternatives: bool = False,
        include_workflows: bool = False,
        include_upstream_lineage: bool = True,
    ) -> dict[str, Any]:
        """Search by target hardware, model, tested framework (library), and task.

        Pass version only for a fixed framework version, model_size when needed,
        and optional query keywords to filter matches. Returns the canonical
        kind="community-search" document (aligned with scripts/community_search.py
        and accepted directly by triage.py --community and case_state.py):
        matching cases, issues, solutions and verification references, supported
        stack recommendations, cross-hardware/cross-model `known_defects` (with
        linked upstream PRs when tracked), and the index identity. No match is a
        normal result. Listed alternatives never replace a fixed version unless
        allow_alternatives is explicitly true. Always inspect `known_defects`
        before bisecting from scratch: reproducing a known defect on new hardware
        is valuable supporting evidence, and when an upstream PR already tracks
        the defect, record supporting evidence with reason=existing_upstream_pr
        instead of drafting a duplicate PR.
        """
        request = dict(hardware=hardware, model=model, library=library, task=task,
                       version=version, model_size=model_size, query=query)
        result = search(index, request, limit=limit, offset=offset, related_limit=related_limit,
                        defect_limit=defect_limit,
                        include_workflows=include_workflows, allow_alternatives=allow_alternatives,
                        upstream_by_case=upstream_cache.load() or None,
                        include_upstream_lineage=include_upstream_lineage)
        result['retrieval'] = index_identity.copy()
        return result

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--transport', choices=('streamable-http', 'stdio'), default='streamable-http')
    parser.add_argument('--host', default='127.0.0.1', help='HTTP bind address')
    parser.add_argument('--port', type=int, default=8769, help='HTTP port')
    parser.add_argument('--allow-host', action='append', default=[], help='allowed HTTP Host header; repeatable')
    parser.add_argument('--allow-origin', action='append', default=[], help='allowed HTTP Origin header; repeatable')
    parser.add_argument('--index', type=Path, default=DEFAULT_INDEX, help='server-local public index snapshot')
    parser.add_argument('--sha256', help='expected SHA-256 of the index snapshot')
    parser.add_argument('--upstream-catalog', type=Path, help='optional server-local upstream.json for live PR enrichment')
    parser.add_argument('--upstream-status', type=Path, help='optional server-local public-pr-status.json for live PR states')
    args = parser.parse_args()
    if args.transport == 'streamable-http':
        if not 1 <= args.port <= 65535:
            parser.error('--port must be between 1 and 65535')
        if args.host not in LOOPBACK_HOSTS and not args.allow_host:
            parser.error('binding outside loopback requires an explicit --allow-host')
    try:
        server = create_server(args.index, index_sha256=args.sha256,
                               upstream_catalog=args.upstream_catalog,
                               upstream_status=args.upstream_status)
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))

    if args.transport == 'stdio':
        server.run('stdio')
        return

    local_hosts = ['127.0.0.1', 'localhost', '[::1]']
    security = TransportSecuritySettings(
        allowed_hosts=[*local_hosts, *(f'{name}:{args.port}' for name in local_hosts), *args.allow_host],
        allowed_origins=args.allow_origin,
    )
    server.run('streamable-http', host=args.host, port=args.port, streamable_http_path='/mcp',
               stateless_http=True, json_response=True, max_request_body_size=64 * 1024,
               transport_security=security)


if __name__ == '__main__':
    main()
