#!/usr/bin/env python3
"""test_vercel_graphrag_db.py — Comprehensive Unit & Integration Test for Vercel GraphRAG Bridge."""

import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from scripts.vercel_graphrag_db_bridge import (
        POSTGRES_SCHEMA_SQL,
        SQLITE_SCHEMA_SQL,
        GraphCommunityBuilder,
        GraphRagExternalDbBridge,
        VercelAIGatewayExtractor,
    )
except ImportError:
    from vercel_graphrag_db_bridge import (
        POSTGRES_SCHEMA_SQL,
        SQLITE_SCHEMA_SQL,
        GraphCommunityBuilder,
        GraphRagExternalDbBridge,
        VercelAIGatewayExtractor,
    )


class TestVercelGraphRagBridge(unittest.TestCase):

    def test_schema_ddl(self):
        """Verify DDL contains all required tables and indexes."""
        for sql in (POSTGRES_SCHEMA_SQL, SQLITE_SCHEMA_SQL):
            self.assertIn("graph_text_units", sql)
            self.assertIn("graph_entities", sql)
            self.assertIn("graph_relationships", sql)
            self.assertIn("graph_communities", sql)
            self.assertIn("graph_community_reports", sql)
        # Index parity between Postgres and SQLite dialects
        for idx in ("entities_name", "entities_type", "comm_level", "reports_community"):
            self.assertIn(f"idx_graph_{idx}", POSTGRES_SCHEMA_SQL)
        for idx in ("entities_name", "entities_type", "comm_level", "reports_community"):
            self.assertIn(f"idx_sqlite_{idx}", SQLITE_SCHEMA_SQL)

    def test_triplet_extraction(self):
        """Test mock triplet extraction extracts expected entities and relations."""
        extractor = VercelAIGatewayExtractor(mock=True)
        sample = "Antigravity deploys Devin to configure Vercel AI Gateway with Neon Postgres."
        entities, rels = extractor.extract_triplets(sample, "tu-test")

        ent_names = [e["name"] for e in entities]
        self.assertIn("Antigravity", ent_names)
        self.assertIn("Devin", ent_names)
        self.assertIn("Vercel", ent_names)
        self.assertIn("Postgres", ent_names)
        self.assertTrue(len(rels) >= 1)
        self.assertEqual(rels[0]["text_unit_ids"], ["tu-test"])

    def test_community_builder(self):
        """Test hierarchical community clustering (Level 0 & Level 1)."""
        entities = [
            {"id": "e1", "name": "A", "type": "T"},
            {"id": "e2", "name": "B", "type": "T"},
            {"id": "e3", "name": "C", "type": "T"},
        ]
        relationships = [
            {"id": "r1", "source_id": "e1", "target_id": "e2", "relation_type": "KNOWS"},
            {"id": "r2", "source_id": "e2", "target_id": "e3", "relation_type": "KNOWS"},
        ]
        comms = GraphCommunityBuilder.build_communities(entities, relationships)
        self.assertTrue(len(comms) >= 1)
        level0 = [c for c in comms if c["level"] == 0]
        self.assertEqual(len(level0), 1)
        self.assertEqual(level0[0]["size"], 3)

    def test_parse_llm_content(self):
        """Gateway LLM JSON maps to internal format; dangling relations dropped."""
        content = {
            "entities": [
                {"name": "vercel", "type": "technology", "description": "Edge platform"},
                {"name": "Postgres", "type": "database", "description": "RDBMS"},
                {"name": "Postgres", "type": "database", "description": "dup"},
            ],
            "relationships": [
                {"source": "Vercel", "target": "postgres", "relation": "integrates with", "description": "hosts"},
                {"source": "missing", "target": "postgres", "relation": "x"},
            ],
        }
        entities, rels = VercelAIGatewayExtractor._parse_llm_content(content, "tu-9")
        self.assertEqual(len(entities), 2)
        self.assertEqual(len(rels), 1)
        self.assertEqual(rels[0]["relation_type"], "INTEGRATES_WITH")
        self.assertTrue(all(e["text_unit_ids"] == ["tu-9"] for e in entities))

    def test_local_search_max_depth(self):
        """max_depth expands traversal beyond direct neighbors."""
        bridge = GraphRagExternalDbBridge()
        with bridge.conn:
            for eid, name in (("e1", "Alpha"), ("e2", "Beta"), ("e3", "Gamma")):
                bridge.conn.execute(
                    "INSERT INTO graph_entities (id, name, type) VALUES (?, ?, ?)", (eid, name, "T"))
            bridge.conn.execute(
                "INSERT INTO graph_relationships (id, source_id, target_id, relation_type) VALUES ('r1', 'e1', 'e2', 'KNOWS')")
            bridge.conn.execute(
                "INSERT INTO graph_relationships (id, source_id, target_id, relation_type) VALUES ('r2', 'e2', 'e3', 'KNOWS')")
        d1 = bridge.local_search("Alpha", max_depth=1)
        self.assertEqual({n["id"] for n in d1["nodes"]}, {"e1", "e2"})
        d2 = bridge.local_search("Alpha", max_depth=2)
        self.assertEqual({n["id"] for n in d2["nodes"]}, {"e1", "e2", "e3"})

    def test_ingest_and_searches(self):
        """Test end-to-end ingestion, local search, and global search."""
        bridge = GraphRagExternalDbBridge()
        text = (
            "Devin integrates Vercel AI Gateway with Neon Postgres database. "
            "GraphRAG enables Knowledge Graph community summaries for accurate reasoning."
        )
        res = bridge.ingest_text(text, doc_uri="doc://test1")
        self.assertTrue(res["entities_count"] > 0)
        self.assertTrue(res["relationships_count"] > 0)
        self.assertTrue(res["communities_count"] > 0)
        self.assertTrue(res["reports_count"] > 0)

        # Local search
        loc = bridge.local_search("Devin")
        self.assertTrue(loc["found"])
        self.assertTrue(len(loc["nodes"]) >= 1)

        # Global search
        glob_res = bridge.global_search()
        self.assertTrue(len(glob_res) >= 1)
        self.assertIn("Summary of", glob_res[0]["title"])

    def test_export_jsonl(self):
        """Test exporting all tables to JSONL."""
        bridge = GraphRagExternalDbBridge()
        bridge.ingest_text("Vercel and Postgres connect through GraphRAG.")
        temp_dir = Path(tempfile.mkdtemp(prefix="graphrag_test_"))
        try:
            bridge.export_jsonl(temp_dir)
            files = list(temp_dir.glob("*.jsonl"))
            self.assertEqual(len(files), 5)
            # check entities file has contents
            ent_file = temp_dir / "graph_entities.jsonl"
            lines = ent_file.read_text(encoding="utf-8").strip().split("\n")
            self.assertTrue(len(lines) >= 1)
            first_obj = json.loads(lines[0])
            self.assertIn("name", first_obj)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def test_sync_to_sqlite_and_postgres_sql(self):
        """External DB sync copies all rows; Postgres emit produces upserts."""
        bridge = GraphRagExternalDbBridge()
        bridge.ingest_text("Vercel integrates Neon Postgres via GraphRAG.")
        temp_dir = Path(tempfile.mkdtemp(prefix="graphrag_sync_"))
        try:
            target = temp_dir / "ext.db"
            stats = bridge.sync_to_sqlite(str(target))
            self.assertGreaterEqual(stats["graph_entities"], 1)
            self.assertGreaterEqual(stats["graph_community_reports"], 1)
            conn = sqlite3.connect(str(target))
            try:
                for tbl, expected in stats.items():
                    cnt = conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
                    self.assertEqual(cnt, expected, tbl)
            finally:
                conn.close()
            sql = bridge.generate_postgres_sync_sql()
            self.assertIn("INSERT INTO graph_entities", sql)
            self.assertIn("ON CONFLICT (id) DO UPDATE", sql)
            self.assertIn("::jsonb", sql)
        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
