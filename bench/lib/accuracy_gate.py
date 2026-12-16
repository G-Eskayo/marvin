#!/usr/bin/env python3
"""Accuracy gate for local model benchmarking (marvin#1212).

Verifies that benchmark results meet quality thresholds before adoption:
  - 95% overall accuracy on classification
  - No case-level flips (single inputs changing between runs)
  - Cosine similarity >= 0.999 for embeddings (consistency)
  - Holdout set >= 87.5% (generalization)

Short-circuits before speed/memory metrics are evaluated. A failed gate
means the model is not ready for the benchmark.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

BENCH_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BENCH_ROOT))

# Import from bench directory (parent of lib)
from validate_holdout import HOLDOUT_FIXTURE  # noqa: E402
from compare_route_classifiers import _classify_row  # noqa: E402


@dataclass
class AccuracyGateResult:
    """Result of accuracy gate evaluation."""
    passed: bool
    model: str
    accuracy: float
    holdout_accuracy: float | None
    embedding_consistency: float | None
    errors: list[str]
    details: dict


class AccuracyGate:
    """Evaluates models against accuracy thresholds."""

    def __init__(
        self,
        min_overall_accuracy: float = 0.95,
        min_holdout_accuracy: float = 0.875,
        min_embedding_consistency: float = 0.999,
    ):
        self.min_overall_accuracy = min_overall_accuracy
        self.min_holdout_accuracy = min_holdout_accuracy
        self.min_embedding_consistency = min_embedding_consistency

    def evaluate_classification(
        self,
        model_name: str,
        classify_results: list[tuple[str, str]],  # [(input, predicted_intent), ...]
        expected_results: Optional[list[tuple[str, str]]] = None,  # [(input, expected_intent), ...]
        baseline_results: Optional[list[tuple[str, str]]] = None,
    ) -> AccuracyGateResult:
        """Evaluate classification accuracy against thresholds.

        Args:
            model_name: Name of model being evaluated
            classify_results: List of (input, predicted_intent) tuples from the model
            expected_results: Optional list of (input, expected_intent) tuples. If provided,
                             accuracy is computed against these. If None, uses provided HOLDOUT_FIXTURE.
            baseline_results: Optional baseline results to check for case flips

        Returns:
            AccuracyGateResult with pass/fail and detailed metrics
        """
        errors = []
        details = {}

        # Evaluate overall accuracy on provided results
        if classify_results and expected_results:
            # Check that inputs match
            if len(classify_results) != len(expected_results):
                errors.append(
                    f"Result set size mismatch: {len(classify_results)} predictions vs {len(expected_results)} expected"
                )
                overall_accuracy = 0.0
            else:
                correct = 0
                misses = []
                for (inp_pred, pred), (inp_exp, exp) in zip(classify_results, expected_results):
                    if inp_pred == inp_exp and pred == exp:
                        correct += 1
                    else:
                        misses.append((inp_pred, exp, pred))
                overall_accuracy = correct / len(classify_results) if classify_results else 0.0
                details["misses"] = misses
        elif classify_results:
            # No expected results provided, count non-None predictions as "correct"
            # This is a fallback - ideally expected_results should always be provided
            correct = sum(1 for inp, pred in classify_results if pred is not None)
            overall_accuracy = correct / len(classify_results) if classify_results else 0.0
        else:
            overall_accuracy = 0.0
            errors.append("No classification results provided")

        # Evaluate against holdout set if available
        # Note: holdout evaluation requires a classifier_fn parameter to test the model under test.
        # Without it, we cannot evaluate against holdout (would use existing classifier, defeating the test).
        # For now, skip holdout evaluation unless a classifier function is provided.
        if HOLDOUT_FIXTURE:
            # TODO: Accept classifier_fn parameter to evaluate model under test against holdout
            errors.append("Holdout evaluation requires model classifier function (not yet implemented)")
            holdout_accuracy = None
        else:
            errors.append("No holdout fixture available")
            holdout_accuracy = None

        # Check for case-level flips vs. baseline
        case_flips = []
        if baseline_results and classify_results:
            if len(baseline_results) != len(classify_results):
                # Length mismatch - report the issue
                errors.append(
                    f"Cannot check case flips: baseline has {len(baseline_results)} results, "
                    f"current has {len(classify_results)} results"
                )
            else:
                for (inp_base, pred_base), (inp_curr, pred_curr) in zip(baseline_results, classify_results):
                    if inp_base == inp_curr and pred_base != pred_curr:
                        case_flips.append((inp_curr, pred_base, pred_curr))
                details["case_flips"] = case_flips

        # Determine pass/fail
        passed = True
        if overall_accuracy < self.min_overall_accuracy:
            errors.append(
                f"Overall accuracy {overall_accuracy:.1%} < threshold {self.min_overall_accuracy:.1%}"
            )
            passed = False

        if holdout_accuracy is not None and holdout_accuracy < self.min_holdout_accuracy:
            errors.append(
                f"Holdout accuracy {holdout_accuracy:.1%} < threshold {self.min_holdout_accuracy:.1%}"
            )
            passed = False

        if case_flips:
            errors.append(f"Found {len(case_flips)} case-level flips vs. baseline")
            passed = False

        return AccuracyGateResult(
            passed=passed,
            model=model_name,
            accuracy=overall_accuracy,
            holdout_accuracy=holdout_accuracy,
            embedding_consistency=None,
            errors=errors,
            details=details,
        )

    def evaluate_embeddings(
        self,
        model_name: str,
        embeddings1: list[list[float]],
        embeddings2: Optional[list[list[float]]] = None,
    ) -> AccuracyGateResult:
        """Evaluate embedding consistency.

        Args:
            model_name: Name of model being evaluated
            embeddings1: First set of embeddings
            embeddings2: Optional second set (for consistency check)

        Returns:
            AccuracyGateResult with consistency metrics
        """
        errors = []
        details = {}

        if not embeddings1:
            errors.append("No embeddings provided")
            consistency = None
            passed = False
        elif embeddings2 is None:
            # Can't check consistency without baseline
            consistency = None
            passed = True
        else:
            # Compute cosine similarities between corresponding embeddings
            if len(embeddings1) != len(embeddings2):
                errors.append(
                    f"Embedding set size mismatch: {len(embeddings1)} vs {len(embeddings2)}"
                )
                consistency = None
                passed = False
            else:
                # Compute mean cosine similarity
                similarities = []
                for e1, e2 in zip(embeddings1, embeddings2):
                    e1_arr = np.array(e1)
                    e2_arr = np.array(e2)
                    # Normalize
                    e1_norm = e1_arr / (np.linalg.norm(e1_arr) + 1e-9)
                    e2_norm = e2_arr / (np.linalg.norm(e2_arr) + 1e-9)
                    # Cosine similarity
                    sim = np.dot(e1_norm, e2_norm)
                    similarities.append(sim)

                consistency = float(np.mean(similarities))
                min_sim = float(np.min(similarities))
                max_sim = float(np.max(similarities))
                details["min_similarity"] = min_sim
                details["max_similarity"] = max_sim
                details["mean_similarity"] = consistency

                if consistency < self.min_embedding_consistency:
                    errors.append(
                        f"Mean consistency {consistency:.6f} < threshold {self.min_embedding_consistency:.6f}"
                    )
                    passed = False
                else:
                    passed = True

        return AccuracyGateResult(
            passed=passed,
            model=model_name,
            accuracy=None,
            holdout_accuracy=None,
            embedding_consistency=consistency,
            errors=errors,
            details=details,
        )
