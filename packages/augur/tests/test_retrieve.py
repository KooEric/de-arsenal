from augur.catalog import Catalog
from augur.retrieve import retrieve, tokenize


def test_tokenize_splits_snake_case() -> None:
    assert {"order", "id", "order_id"} <= tokenize("order_id")


def test_retrieve_prefers_matching_table(catalog: Catalog) -> None:
    hits = retrieve("How many orders are paid?", catalog, top_k=1)
    assert [h.table for h in hits] == ["orders"]


def test_retrieve_sample_value_pulls_table(catalog: Catalog) -> None:
    hits = retrieve("count rows with status refunded", catalog, top_k=1)
    assert hits[0].table == "orders"


def test_retrieve_join_question_returns_both(catalog: Catalog) -> None:
    hits = retrieve("Total paid revenue per product name", catalog, top_k=2)
    assert {h.table for h in hits} == {"orders", "products"}


def test_retrieve_falls_back_to_all_when_no_overlap(catalog: Catalog) -> None:
    hits = retrieve("도시별 고객 수", catalog, top_k=3)
    assert len(hits) == 3  # 한국어 질문: 어휘 겹침 0 → 전체 반환 (한계를 숨기지 않는다)


def _products(samples: tuple[str, ...]) -> Catalog:
    from augur.catalog import ColumnDoc, SchemaDoc

    def doc(table: str, cols: tuple[ColumnDoc, ...]) -> SchemaDoc:
        return SchemaDoc(table=table, path=f"{table}.parquet", row_count=7, columns=cols)

    return Catalog(
        tables=(
            doc("orders", (ColumnDoc(name="amount", dtype="DOUBLE"),)),
            doc(
                "products",
                (ColumnDoc(name="product_name", dtype="VARCHAR", samples=samples),),
            ),
        )
    )


def test_multi_word_sample_value_pulls_table() -> None:
    """Before, 'Cloud Credits' never equalled one question token, so products scored 0 and
    was dropped; the model then saw only orders and answered UNANSWERABLE."""
    catalog = _products(("Cloud Credits", "IDE License"))
    hits = retrieve("How many orders for cloud credits?", catalog)
    assert {d.table for d in hits} == {"orders", "products"}
    assert retrieve("Total revenue from the IDE license", catalog)[0].table == "products"


def test_multi_word_sample_needs_every_word() -> None:
    from augur.retrieve import LexicalScorer

    products = _products(("Cloud Credits",)).tables[1]
    assert LexicalScorer().score("Show cloud usage", products) == 0
    assert LexicalScorer().score("Show cloud credits usage", products) == 1.0
