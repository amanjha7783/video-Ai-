from evaluate import score


def test_metrics_count_repeated_predictions_once():
    result = score(
        {
            "speech": [{"reference": "one two", "prediction": "one three"}],
            "queries": [{"relevant": [2, 3], "ranked": [1, 2, 3], "citation_supported": [True, False]}],
            "boards": [{"reference": [1, 5], "prediction": [1, 1, 6]}],
            "duplicates": [{"reference": False, "prediction": True}],
        },
        k=2,
    )
    assert result["wer"] == 0.5 and result["cer"] > 0
    assert result["board_precision"] == 2 / 3 and result["board_recall"] == 1
    assert result["recall@2"] == result["mrr"] == result["citation_accuracy"] == 0.5
    assert result["duplicate_accuracy"] == 0
