import pytest

from ddocgraph.extractors.base import ExtractionResult
from ddocgraph.models import (
    Edge,
    EdgeType,
    SourceKind,
    Tier,
    table_id,
)


def test_table_id_normalises_brackets_case_schema():
    assert table_id("dbo", "[Message]") == "table:dbo.message"
    assert table_id("DBO", '"Message"') == "table:dbo.message"


def _tier(kind: SourceKind, confidence: float) -> Tier:
    return Edge("a", "b", EdgeType.DEPENDS_ON, kind, confidence=confidence).tier


def test_tier_derivation_table():
    assert _tier(SourceKind.GIT_COCHANGE, 1.0) == Tier.AMBIGUOUS
    assert _tier(SourceKind.CSPROJ, 1.0) == Tier.EXTRACTED
    assert _tier(SourceKind.CSPROJ, 0.9) == Tier.INFERRED
    assert _tier(SourceKind.EF6_CONFIG, 0.95) == Tier.EXTRACTED
    assert _tier(SourceKind.EF6_CONFIG, 0.5) == Tier.INFERRED
    assert _tier(SourceKind.EF6_CONVENTION, 1.0) == Tier.INFERRED
    assert _tier(SourceKind.EF6_JOIN, 1.0) == Tier.INFERRED
    assert _tier(SourceKind.CS_USING, 1.0) == Tier.INFERRED
    assert _tier(SourceKind.CS_INHERIT, 1.0) == Tier.INFERRED
    assert _tier(SourceKind.CS_DI, 1.0) == Tier.INFERRED
    assert _tier(SourceKind.ROUTE_DISPATCH, 1.0) == Tier.INFERRED
    assert _tier(SourceKind.MESSAGE_DISPATCH, 1.0) == Tier.INFERRED
    assert _tier(SourceKind.RAW_SQL, 1.0) == Tier.INFERRED
    assert _tier(SourceKind.JS_IMPORT, 1.0) == Tier.INFERRED


@pytest.mark.parametrize("kind", [SourceKind.ROSLYN_INHERIT, SourceKind.ROSLYN_DI, SourceKind.ROSLYN_REF])
def test_roslyn_edges_are_extracted(kind):
    assert _tier(kind, 1.0) == Tier.EXTRACTED


def test_edge_key_includes_type_and_source_kind():
    reads = Edge("f", "t", EdgeType.READS, SourceKind.RAW_SQL)
    writes = Edge("f", "t", EdgeType.WRITES, SourceKind.RAW_SQL)
    other = Edge("f", "t", EdgeType.READS, SourceKind.EF6_CONFIG)
    assert reads.key == ("f", "t", "reads", "raw_sql")
    assert len({reads.key, writes.key, other.key}) == 3


def test_bump_caps_samples_at_five():
    result = ExtractionResult()
    for i in range(8):
        result.bump("dropped", sample=f"s{i}")
    result.bump("dropped")
    assert result.counters["dropped"] == 9
    assert result.samples["dropped"] == ["s0", "s1", "s2", "s3", "s4"]
