#!/usr/bin/env python3
"""vercel_graphrag_db_bridge.py — Vercel AI Gateway & External DB GraphRAG Bridge.

Provides a unified GraphRAG database interface supporting:
1. Standard GraphRAG schema (Entities, Relationships, Communities, Community Reports, TextUnits)
   compatible with Vercel Postgres (Neon), SQLite, and demo-1 H2 (lmsdb).
2. Vercel AI Gateway (ai-gateway.vercel.sh) multi-model extractor for triplets & community reports
   with safe offline/mock fallback (0 cost, 0 external leak).
3. Hierarchical community clustering and Local / Global GraphRAG search interfaces.
4. JSONL & SQL DDL export/sync utilities for external database operations.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]

# ---------------------------------------------------------------------------
# 1. Database Schema DDL (Postgres / Neon vs SQLite / H2)
# ---------------------------------------------------------------------------

POSTGRES_SCHEMA_SQL = """-- Vercel Postgres (Neon) GraphRAG Schema
CREATE TABLE IF NOT EXISTS graph_text_units (
    id VARCHAR(64) PRIMARY KEY,
    text TEXT NOT NULL,
    doc_uri TEXT,
    n_tokens INTEGER DEFAULT 0,
    embedding_json JSONB,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS graph_entities (
    id VARCHAR(64) PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    type VARCHAR(64) NOT NULL,
    description TEXT,
    text_unit_ids JSONB DEFAULT '[]'::jsonb,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_graph_entities_name ON graph_entities(name);
CREATE INDEX IF NOT EXISTS idx_graph_entities_type ON graph_entities(type);

CREATE TABLE IF NOT EXISTS graph_relationships (
    id VARCHAR(64) PRIMARY KEY,
    source_id VARCHAR(64) NOT NULL REFERENCES graph_entities(id) ON DELETE CASCADE,
    target_id VARCHAR(64) NOT NULL REFERENCES graph_entities(id) ON DELETE CASCADE,
    relation_type VARCHAR(128) NOT NULL,
    description TEXT,
    weight REAL DEFAULT 1.0,
    text_unit_ids JSONB DEFAULT '[]'::jsonb,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_graph_rel_source ON graph_relationships(source_id);
CREATE INDEX IF NOT EXISTS idx_graph_rel_target ON graph_relationships(target_id);

CREATE TABLE IF NOT EXISTS graph_communities (
    id VARCHAR(64) PRIMARY KEY,
    parent_id VARCHAR(64),
    level INTEGER NOT NULL DEFAULT 0,
    title VARCHAR(255) NOT NULL,
    entity_ids JSONB DEFAULT '[]'::jsonb,
    relationship_ids JSONB DEFAULT '[]'::jsonb,
    size INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_graph_comm_level ON graph_communities(level);

CREATE TABLE IF NOT EXISTS graph_community_reports (
    id VARCHAR(64) PRIMARY KEY,
    community_id VARCHAR(64) NOT NULL REFERENCES graph_communities(id) ON DELETE CASCADE,
    level INTEGER NOT NULL DEFAULT 0,
    title VARCHAR(255) NOT NULL,
    summary TEXT NOT NULL,
    rating REAL DEFAULT 5.0,
    findings JSONB DEFAULT '[]'::jsonb,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_graph_reports_community ON graph_community_reports(community_id);
"""

SQLITE_SCHEMA_SQL = """-- SQLite / H2 Local GraphRAG Schema
CREATE TABLE IF NOT EXISTS graph_text_units (
    id TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    doc_uri TEXT,
    n_tokens INTEGER DEFAULT 0,
    embedding_json TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS graph_entities (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    type TEXT NOT NULL,
    description TEXT,
    text_unit_ids TEXT DEFAULT '[]',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_sqlite_entities_name ON graph_entities(name);
CREATE INDEX IF NOT EXISTS idx_sqlite_entities_type ON graph_entities(type);

CREATE TABLE IF NOT EXISTS graph_relationships (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    relation_type TEXT NOT NULL,
    description TEXT,
    weight REAL DEFAULT 1.0,
    text_unit_ids TEXT DEFAULT '[]',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(source_id) REFERENCES graph_entities(id) ON DELETE CASCADE,
    FOREIGN KEY(target_id) REFERENCES graph_entities(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_sqlite_rel_source ON graph_relationships(source_id);
CREATE INDEX IF NOT EXISTS idx_sqlite_rel_target ON graph_relationships(target_id);

CREATE TABLE IF NOT EXISTS graph_communities (
    id TEXT PRIMARY KEY,
    parent_id TEXT,
    level INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    entity_ids TEXT DEFAULT '[]',
    relationship_ids TEXT DEFAULT '[]',
    size INTEGER NOT NULL DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_sqlite_comm_level ON graph_communities(level);

CREATE TABLE IF NOT EXISTS graph_community_reports (
    id TEXT PRIMARY KEY,
    community_id TEXT NOT NULL,
    level INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    rating REAL DEFAULT 5.0,
    findings TEXT DEFAULT '[]',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(community_id) REFERENCES graph_communities(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_sqlite_reports_community ON graph_community_reports(community_id);
"""

# Columns stored as JSONB on Postgres (TEXT json on SQLite)
_PG_JSONB_COLS = {"embedding_json", "text_unit_ids", "entity_ids", "relationship_ids", "findings"}

_GRAPH_TABLES = [
    "graph_text_units",
    "graph_entities",
    "graph_relationships",
    "graph_communities",
    "graph_community_reports",
]


def _pg_literal(value: Any, column: str) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, (int, float)):
        return repr(value)
    text = str(value).replace("'", "''")
    if column in _PG_JSONB_COLS:
        return f"'{text}'::jsonb"
    return f"'{text}'"

# ---------------------------------------------------------------------------
# 2. Vercel AI Gateway Extractor & Mock Fallback
# ---------------------------------------------------------------------------

class VercelAIGatewayExtractor:
    """Interface to Vercel AI Gateway for Graph entity/relationship extraction and summarization."""

    def __init__(self, api_key: Optional[str] = None, mock: bool = True):
        self.api_key = api_key or os.getenv("AI_GATEWAY_API_KEY", "")
        self.gateway_host = os.getenv("AI_GATEWAY_HOST", "ai-gateway.vercel.sh")
        self.mock = mock or (not self.api_key)

    def extract_triplets(self, text: str, text_unit_id: str = "tu-1") -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Extracts entities and relationships from raw text.
        Returns: (entities, relationships)
        """
        if self.mock:
            return self._mock_extract(text, text_unit_id)
        # In live mode, requests Vercel AI Gateway
        return self._live_extract(text, text_unit_id)

    def _mock_extract(self, text: str, text_unit_id: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Deterministic NLP rule-based triplet extraction for testing without API costs."""
        entities: Dict[str, Dict[str, Any]] = {}
        relationships: List[Dict[str, Any]] = []

        # Heuristic keywords for tech / domains
        patterns = [
            (r"\b(Postgres|PostgreSQL|Neon|Vercel|Upstash|Redis|Neo4j|H2|GraphRAG|LLM|Spring Boot|FastAPI)\b", "TECHNOLOGY"),
            (r"\b(Devin|Codex|Grok|Antigravity|Agy)\b", "AGENT"),
            (r"\b(Database|Vector DB|Graph DB|Knowledge Graph|API Gateway|Schema|Cache)\b", "CONCEPT"),
        ]

        found_by_pos = []
        for pat, ent_type in patterns:
            for match in re.finditer(pat, text, re.IGNORECASE):
                canon = match.group(0).strip()
                start = match.start()
                found_by_pos.append((start, canon, ent_type))

        found_by_pos.sort(key=lambda x: x[0])

        for _, name, ent_type in found_by_pos:
            canon_name = name.title()
            ent_id = f"ent-{hashlib.sha256(canon_name.lower().encode()).hexdigest()[:12]}"
            if ent_id not in entities:
                entities[ent_id] = {
                    "id": ent_id,
                    "name": canon_name,
                    "type": ent_type,
                    "description": f"{canon_name} identified in text context.",
                    "text_unit_ids": [text_unit_id],
                }

        # Form relations between contiguous entities in sentence
        ent_list = list(entities.values())
        for i in range(len(ent_list) - 1):
            src = ent_list[i]
            tgt = ent_list[i + 1]
            rel_type = "CONNECTS_TO"
            if src["type"] == "AGENT" and tgt["type"] == "TECHNOLOGY":
                rel_type = "OPERATES"
            elif src["type"] == "TECHNOLOGY" and tgt["type"] == "CONCEPT":
                rel_type = "IMPLEMENTS"
            elif src["type"] == "TECHNOLOGY" and tgt["type"] == "TECHNOLOGY":
                rel_type = "INTEGRATES_WITH"

            rel_seed = f"{src['id']}_{tgt['id']}_{rel_type}".encode()
            rel_id = f"rel-{hashlib.sha256(rel_seed).hexdigest()[:12]}"
            relationships.append({
                "id": rel_id,
                "source_id": src["id"],
                "target_id": tgt["id"],
                "relation_type": rel_type,
                "description": f"{src['name']} {rel_type.lower().replace('_', ' ')} {tgt['name']}",
                "weight": 1.0,
                "text_unit_ids": [text_unit_id],
            })

        return list(entities.values()), relationships

    def _live_extract(self, text: str, text_unit_id: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        # Live endpoint call to Vercel AI Gateway (if key present and explicitly enabled)
        # Fallback to mock on network/auth failure
        try:
            import urllib.request
            url = f"https://{self.gateway_host}/v1/chat/completions"
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            }
            prompt = (
                "Extract knowledge graph triplets in JSON format. Return: {\"entities\": [{\"name\": str, \"type\": str, \"description\": str}], "
                "\"relationships\": [{\"source\": str, \"target\": str, \"relation\": str, \"description\": str}]}"
            )
            payload = {
                "model": "openai/gpt-4o-mini",
                "messages": [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": text},
                ],
                "response_format": {"type": "json_object"},
            }
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                content = json.loads(data["choices"][0]["message"]["content"])
                entities, relationships = self._parse_llm_content(content, text_unit_id)
                if entities or relationships:
                    return entities, relationships
                return self._mock_extract(text, text_unit_id)
        except Exception:
            return self._mock_extract(text, text_unit_id)

    @staticmethod
    def _parse_llm_content(content: Dict[str, Any], text_unit_id: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Maps raw LLM gateway JSON output into the internal deterministic format."""
        entities: Dict[str, Dict[str, Any]] = {}
        name_to_id: Dict[str, str] = {}
        for raw in content.get("entities") or []:
            name = str(raw.get("name", "")).strip()
            if not name:
                continue
            canon_name = name.title()
            ent_id = f"ent-{hashlib.sha256(canon_name.lower().encode()).hexdigest()[:12]}"
            if ent_id in entities:
                continue
            entities[ent_id] = {
                "id": ent_id,
                "name": canon_name,
                "type": str(raw.get("type", "CONCEPT")).upper(),
                "description": str(raw.get("description", "")),
                "text_unit_ids": [text_unit_id],
            }
            name_to_id[name.lower()] = ent_id
            name_to_id[canon_name.lower()] = ent_id

        relationships: List[Dict[str, Any]] = []
        for raw in content.get("relationships") or []:
            src_id = name_to_id.get(str(raw.get("source", "")).strip().lower())
            tgt_id = name_to_id.get(str(raw.get("target", "")).strip().lower())
            if not src_id or not tgt_id:
                continue
            rel_type = str(raw.get("relation", "CONNECTS_TO")).upper().replace(" ", "_") or "CONNECTS_TO"
            rel_seed = f"{src_id}_{tgt_id}_{rel_type}".encode()
            rel_id = f"rel-{hashlib.sha256(rel_seed).hexdigest()[:12]}"
            relationships.append({
                "id": rel_id,
                "source_id": src_id,
                "target_id": tgt_id,
                "relation_type": rel_type,
                "description": str(raw.get("description", "")),
                "weight": 1.0,
                "text_unit_ids": [text_unit_id],
            })
        return list(entities.values()), relationships

    def _live_summarize(self, community: Dict[str, Any], ent_names: List[str]) -> Optional[str]:
        """Attempts a gateway-backed community summary; returns None on any failure."""
        try:
            import urllib.request
            url = f"https://{self.gateway_host}/v1/chat/completions"
            payload = {
                "model": "openai/gpt-4o-mini",
                "messages": [
                    {"role": "system", "content": "Summarize this knowledge-graph community in one or two sentences."},
                    {"role": "user", "content": f"Community '{community['title']}' entities: {', '.join(ent_names)}"},
                ],
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return str(data["choices"][0]["message"]["content"]).strip() or None
        except Exception:
            return None

    def generate_community_report(self, community: Dict[str, Any], entities: List[Dict[str, Any]],
                                  relationships: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Generates a hierarchical Community Report summarizing a graph cluster."""
        ent_names = [e["name"] for e in entities if e["id"] in community.get("entity_ids", [])]
        summary = f"Community '{community['title']}' comprises {len(ent_names)} core entities: {', '.join(ent_names[:5])}."
        if not self.mock:
            summary = self._live_summarize(community, ent_names) or summary
        findings = [
            f"Key relationship nexus around {ent_names[0]}" if ent_names else "Sparse entity cluster",
            f"Cluster depth level {community.get('level', 0)} providing structural GraphRAG cohesion.",
        ]
        comm_id_val = community["id"]
        report_seed = f"{comm_id_val}_report".encode()
        report_id = f"rep-{hashlib.sha256(report_seed).hexdigest()[:12]}"
        return {
            "id": report_id,
            "community_id": community["id"],
            "level": community.get("level", 0),
            "title": f"Summary of {community['title']}",
            "summary": summary,
            "rating": 7.5,
            "findings": findings,
            "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }

# ---------------------------------------------------------------------------
# 3. Graph Community Builder (Connected Components / Leiden clustering)
# ---------------------------------------------------------------------------

class GraphCommunityBuilder:
    """Partitions entities and relationships into hierarchical communities."""

    @staticmethod
    def build_communities(entities: List[Dict[str, Any]], relationships: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        adj = collections.defaultdict(set)
        for r in relationships:
            adj[r["source_id"]].add(r["target_id"])
            adj[r["target_id"]].add(r["source_id"])

        visited = set()
        communities = []
        comm_idx = 0

        # Level 0 communities (Connected components)
        for ent in entities:
            e_id = ent["id"]
            if e_id in visited:
                continue
            # BFS to find component
            queue = [e_id]
            visited.add(e_id)
            comp_entities = []
            while queue:
                curr = queue.pop(0)
                comp_entities.append(curr)
                for neighbor in adj[curr]:
                    if neighbor not in visited:
                        visited.add(neighbor)
                        queue.append(neighbor)

            comp_rel_ids = [
                r["id"] for r in relationships
                if r["source_id"] in comp_entities and r["target_id"] in comp_entities
            ]

            ent_map = {e["id"]: e["name"] for e in entities}
            lead_name = ent_map.get(comp_entities[0], f"Cluster-{comm_idx}")
            comm_id = f"comm-0-{comm_idx}"
            communities.append({
                "id": comm_id,
                "parent_id": None,
                "level": 0,
                "title": f"{lead_name} Cluster",
                "entity_ids": comp_entities,
                "relationship_ids": comp_rel_ids,
                "size": len(comp_entities),
            })
            comm_idx += 1

        # Level 1 Macro Community (Rollup)
        if len(communities) > 1:
            all_ent = [e["id"] for e in entities]
            all_rel = [r["id"] for r in relationships]
            communities.append({
                "id": "comm-1-root",
                "parent_id": None,
                "level": 1,
                "title": "Global System Knowledge Macro-Cluster",
                "entity_ids": all_ent,
                "relationship_ids": all_rel,
                "size": len(all_ent),
            })
            for c in communities:
                if c["level"] == 0:
                    c["parent_id"] = "comm-1-root"

        return communities

# ---------------------------------------------------------------------------
# 4. In-Memory / SQLite Graph Database Store & Search Interface
# ---------------------------------------------------------------------------

class GraphRagExternalDbBridge:
    """Manages GraphRAG data lifecycle and external DB syncing."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or ":memory:"
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self._init_db()
        self.extractor = VercelAIGatewayExtractor(mock=True)

    def _init_db(self):
        with self.conn:
            self.conn.executescript(SQLITE_SCHEMA_SQL)

    def ingest_text(self, text: str, doc_uri: str = "doc://manual") -> Dict[str, Any]:
        """Ingests a text unit, extracts triplets, builds communities, generates reports, and stores."""
        tu_id = f"tu-{hashlib.sha256(text.encode()).hexdigest()[:12]}"
        entities, relationships = self.extractor.extract_triplets(text, text_unit_id=tu_id)
        communities = GraphCommunityBuilder.build_communities(entities, relationships)
        reports = [
            self.extractor.generate_community_report(c, entities, relationships)
            for c in communities
        ]

        with self.conn:
            # Store TextUnit
            self.conn.execute(
                "INSERT OR REPLACE INTO graph_text_units (id, text, doc_uri, n_tokens) VALUES (?, ?, ?, ?)",
                (tu_id, text, doc_uri, len(text.split())),
            )
            # Store Entities
            for e in entities:
                self.conn.execute(
                    "INSERT OR REPLACE INTO graph_entities (id, name, type, description, text_unit_ids) VALUES (?, ?, ?, ?, ?)",
                    (e["id"], e["name"], e["type"], e["description"], json.dumps(e["text_unit_ids"])),
                )
            # Store Relationships
            for r in relationships:
                self.conn.execute(
                    "INSERT OR REPLACE INTO graph_relationships (id, source_id, target_id, relation_type, description, weight, text_unit_ids) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (r["id"], r["source_id"], r["target_id"], r["relation_type"], r["description"], r["weight"], json.dumps(r["text_unit_ids"])),
                )
            # Store Communities
            for c in communities:
                self.conn.execute(
                    "INSERT OR REPLACE INTO graph_communities (id, parent_id, level, title, entity_ids, relationship_ids, size) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (c["id"], c["parent_id"], c["level"], c["title"], json.dumps(c["entity_ids"]), json.dumps(c["relationship_ids"]), c["size"]),
                )
            # Store Reports
            for rep in reports:
                self.conn.execute(
                    "INSERT OR REPLACE INTO graph_community_reports (id, community_id, level, title, summary, rating, findings) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (rep["id"], rep["community_id"], rep["level"], rep["title"], rep["summary"], rep["rating"], json.dumps(rep["findings"])),
                )

        return {
            "text_unit_id": tu_id,
            "entities_count": len(entities),
            "relationships_count": len(relationships),
            "communities_count": len(communities),
            "reports_count": len(reports),
        }

    def local_search(self, entity_name: str, max_depth: int = 1) -> Dict[str, Any]:
        """Local Search: queries specific entity node and traverses connected relationship edges."""
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM graph_entities WHERE name LIKE ?", (f"%{entity_name}%",))
        root_nodes = [dict(row) for row in cursor.fetchall()]
        if not root_nodes:
            return {"query": entity_name, "found": False, "nodes": [], "edges": []}

        max_depth = max(1, int(max_depth))
        node_ids = {n["id"] for n in root_nodes}
        frontier = set(node_ids)
        edges: List[Dict[str, Any]] = []
        seen_edge_ids = set()
        for _ in range(max_depth):
            if not frontier:
                break
            placeholders = ",".join("?" for _ in frontier)
            cursor.execute(
                f"SELECT * FROM graph_relationships WHERE source_id IN ({placeholders}) OR target_id IN ({placeholders})",
                list(frontier) + list(frontier),
            )
            next_frontier: set = set()
            for e in (dict(row) for row in cursor.fetchall()):
                if e["id"] not in seen_edge_ids:
                    seen_edge_ids.add(e["id"])
                    edges.append(e)
                for end in (e["source_id"], e["target_id"]):
                    if end not in node_ids:
                        next_frontier.add(end)
            node_ids |= next_frontier
            frontier = next_frontier

        cursor.execute(
            f"SELECT * FROM graph_entities WHERE id IN ({','.join('?' for _ in node_ids)})",
            list(node_ids),
        )
        all_nodes = [dict(row) for row in cursor.fetchall()]

        return {
            "query": entity_name,
            "found": True,
            "nodes": all_nodes,
            "edges": edges,
        }

    def global_search(self, topic: str = "") -> List[Dict[str, Any]]:
        """Global Search: queries community reports to provide macro-level summaries."""
        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM graph_community_reports ORDER BY level DESC, rating DESC")
        reports = [dict(row) for row in cursor.fetchall()]
        for r in reports:
            if isinstance(r.get("findings"), str):
                r["findings"] = json.loads(r["findings"])
        return reports

    def export_jsonl(self, out_dir: Path):
        """Exports all graph tables to JSONL files for external DB sync / ingestion."""
        out_dir.mkdir(parents=True, exist_ok=True)
        for tbl in _GRAPH_TABLES:
            cursor = self.conn.cursor()
            cursor.execute(f"SELECT * FROM {tbl}")
            rows = [dict(row) for row in cursor.fetchall()]
            file_path = out_dir / f"{tbl}.jsonl"
            with open(file_path, "w", encoding="utf-8") as f:
                for row in rows:
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def sync_to_sqlite(self, target_path: str) -> Dict[str, int]:
        """Pushes all graph rows into an external SQLite database file (same schema)."""
        synced: Dict[str, int] = {}
        target = sqlite3.connect(str(target_path))
        try:
            with target:
                target.executescript(SQLITE_SCHEMA_SQL)
                cursor = self.conn.cursor()
                for tbl in _GRAPH_TABLES:
                    cursor.execute(f"SELECT * FROM {tbl}")
                    rows = [dict(row) for row in cursor.fetchall()]
                    for row in rows:
                        cols = list(row.keys())
                        placeholders = ",".join("?" for _ in cols)
                        target.execute(
                            f"INSERT OR REPLACE INTO {tbl} ({','.join(cols)}) VALUES ({placeholders})",
                            [row[c] for c in cols],
                        )
                    synced[tbl] = len(rows)
        finally:
            target.close()
        return synced

    def generate_postgres_sync_sql(self) -> str:
        """Emits Postgres-compatible upsert statements for Vercel Postgres/Neon sync."""
        statements: List[str] = []
        cursor = self.conn.cursor()
        for tbl in _GRAPH_TABLES:
            cursor.execute(f"SELECT * FROM {tbl}")
            rows = [dict(row) for row in cursor.fetchall()]
            for row in rows:
                cols = list(row.keys())
                vals = ", ".join(_pg_literal(row[c], c) for c in cols)
                updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c != "id")
                statements.append(
                    f"INSERT INTO {tbl} ({', '.join(cols)}) VALUES ({vals}) "
                    f"ON CONFLICT (id) DO UPDATE SET {updates};"
                )
        return "\n".join(statements) + ("\n" if statements else "")

    def get_stats(self) -> Dict[str, int]:
        cursor = self.conn.cursor()
        stats = {}
        for tbl in _GRAPH_TABLES:
            cursor.execute(f"SELECT COUNT(*) FROM {tbl}")
            stats[tbl] = cursor.fetchone()[0]
        return stats

# ---------------------------------------------------------------------------
# 5. CLI & Entry Point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Vercel AI Gateway & External DB GraphRAG Bridge")
    subparsers = parser.add_subparsers(dest="command")

    # schema command
    schema_parser = subparsers.add_parser("schema", help="Show database DDL schema")
    schema_parser.add_argument("--dialect", choices=["postgres", "neon", "sqlite", "h2"], default="postgres")

    # ingest command
    ingest_parser = subparsers.add_parser("ingest", help="Ingest sample text into GraphRAG")
    ingest_parser.add_argument("--text", type=str, required=True, help="Text to ingest")
    ingest_parser.add_argument("--doc-uri", type=str, default="doc://cli")

    # search command
    search_parser = subparsers.add_parser("search", help="Query GraphRAG")
    search_parser.add_argument("--mode", choices=["local", "global"], default="local")
    search_parser.add_argument("--query", type=str, required=True)

    args = parser.parse_args()

    if args.command == "schema":
        if args.dialect in ("postgres", "neon"):
            print(POSTGRES_SCHEMA_SQL)
        else:
            print(SQLITE_SCHEMA_SQL)
    elif args.command == "ingest":
        bridge = GraphRagExternalDbBridge()
        res = bridge.ingest_text(args.text, args.doc_uri)
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif args.command == "search":
        bridge = GraphRagExternalDbBridge()
        # Seed sample data first
        sample = (
            "Antigravity orchestrated Devin to connect Vercel AI Gateway with Neon Postgres database. "
            "GraphRAG utilizes Knowledge Graph entities and Community Reports to provide hybrid context retrieval."
        )
        bridge.ingest_text(sample)
        if args.mode == "local":
            out = bridge.local_search(args.query)
            print(json.dumps(out, indent=2, ensure_ascii=False))
        else:
            out = bridge.global_search(args.query)
            print(json.dumps(out, indent=2, ensure_ascii=False))
    else:
        parser.print_help()

if __name__ == "__main__":
    main()
