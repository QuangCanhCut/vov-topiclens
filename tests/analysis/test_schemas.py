"""Kiểm thử đơn vị cho `vov_data_analysis.schemas` và JSON Schema Draft 2020-12."""

from __future__ import annotations

import json
import math
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from pydantic import ValidationError

from vov_data_analysis import schemas
from vov_data_analysis.config import REPO_ROOT, load_analysis_config
from vov_data_analysis.schemas import (
    CANONICAL_ANALYSIS_MODULES,
    AsrAnalysisResult,
    AudioStatsResult,
    CategoryAuditResult,
    CategoryAuditStatus,
    CorpusStatsResult,
    DedupAuditResult,
    DistributionSummary,
    EdaOutputManifest,
    EdaSummaryReport,
    InputFingerprints,
    ManifestArtifactItem,
    ModuleExecutionRecord,
    ModuleRunState,
    Qwen3PromptBudgetSummary,
    QwenPromptProfileSummary,
    ReviewStatus,
    RunMetadata,
    SignedDistributionSummary,
    TechnicalStatus,
    TfidfNgramSummary,
    TokenAnalysisResult,
    TokenizerModelSummary,
    TopicDiscoveryResult,
    TopicKMetrics,
    TranscriptStatsResult,
    export_eda_report_json_schema,
)
from vov_data_preprocessing.schemas import QualityFlag

HEX_A = "a" * 64
HEX_B = "b" * 64
HEX_C = "c" * 64
HEX_D = "d" * 64


def _sample_dist(
    *, base: float = 10.0, scale: float = 1.0, count: int = 8
) -> DistributionSummary:
    return DistributionSummary(
        count=count,
        mean=base + 5.0 * scale,
        std=2.0 * scale,
        min=base,
        p10=base + 1.0 * scale,
        p25=base + 2.0 * scale,
        p50=base + 5.0 * scale,
        p75=base + 8.0 * scale,
        p90=base + 9.0 * scale,
        p95=base + 9.5 * scale,
        p99=base + 9.9 * scale,
        max=base + 10.0 * scale,
        iqr=6.0 * scale,
    )


def _sample_fingerprints(*, is_trial_input: bool = False) -> InputFingerprints:
    return InputFingerprints(
        processed_summary_sha256=HEX_A,
        processed_records_sha256=HEX_B,
        interim_meta_sha256=HEX_C,
        phase02_schema_version="1.0.0",
        phase02_total_records=8,
        phase02_from_interim=True,
        is_trial_input=is_trial_input,
    )


def _sample_safe_config(tmp_repo: Path):
    cfg = load_analysis_config(
        tmp_repo / "configs" / "analysis.example.yaml",
        cli_overrides={
            "token_analysis": {
                "expected_processed_records_sha256": HEX_B,
                "qwen3_8b": {
                    "enabled": True,
                    "local_path": "C:/private_machine_secret/qwen_sentinel",
                },
                "models": [
                    {
                        "name": "phobert_base_v2",
                        "local_path": "C:/private_machine_secret/phobert_sentinel",
                        "expected_core_resource_sha256": HEX_A,
                        "enabled": True,
                    },
                    {
                        "name": "bamibert",
                        "local_path": "C:/private_machine_secret/bamibert_sentinel",
                        "expected_core_resource_sha256": HEX_C,
                        "enabled": True,
                    },
                ],
            }
        },
        repo_root=tmp_repo,
    )
    return cfg.to_safe_snapshot(), cfg.config_snapshot_sha256()


def _build_complete_report(tmp_repo: Path) -> tuple[EdaSummaryReport, str]:
    safe_cfg, cfg_sha = _sample_safe_config(tmp_repo)
    executions = [
        ModuleExecutionRecord(
            module_name=name,  # type: ignore[arg-type]
            status=ModuleRunState.COMPLETED,
            duration_sec=0.12,
            resource_fingerprints={
                "phobert_base_v2": HEX_A,
                "phobert_base_v2.core_resource_sha256": HEX_A,
                "bamibert": HEX_B,
                "bamibert.core_resource_sha256": HEX_C,
                "tfidf": HEX_C,
                "qwen3_8b": HEX_D,
            }
            if name == "token_analysis"
            else {},
        )
        for name in CANONICAL_ANALYSIS_MODULES
    ]
    tf_u = _sample_dist(base=10.0, count=7)
    tf_g = _sample_dist(base=9.0, count=7)
    tf_f = _sample_dist(base=24.0, count=7)
    tf_d = _sample_dist(base=15.0, count=7)
    qw_prompt = _sample_dist(base=40.0, count=7)
    qw_req = _sample_dist(base=104.0, count=7)
    qw_rem = SignedDistributionSummary(
        count=7,
        mean=32768.0 - qw_req.mean,
        std=qw_req.std,
        min=32768.0 - qw_req.max,
        p10=32768.0 - qw_req.p90,
        p25=32768.0 - qw_req.p75,
        p50=32768.0 - qw_req.p50,
        p75=32768.0 - qw_req.p25,
        p90=32768.0 - qw_req.p10,
        p95=32768.0 - qw_req.min - 0.5,
        p99=32768.0 - qw_req.min - 0.1,
        max=32768.0 - qw_req.min,
        iqr=qw_req.iqr,
    )
    qw_headroom = DistributionSummary(
        count=7,
        mean=qw_rem.mean,
        std=qw_rem.std,
        min=qw_rem.min,
        p10=qw_rem.p10,
        p25=qw_rem.p25,
        p50=qw_rem.p50,
        p75=qw_rem.p75,
        p90=qw_rem.p90,
        p95=qw_rem.p95,
        p99=qw_rem.p99,
        max=qw_rem.max,
        iqr=qw_rem.iqr,
    )
    qw_shortfall = DistributionSummary(
        count=7,
        mean=0.0,
        std=0.0,
        min=0.0,
        p10=0.0,
        p25=0.0,
        p50=0.0,
        p75=0.0,
        p90=0.0,
        p95=0.0,
        p99=0.0,
        max=0.0,
        iqr=0.0,
    )
    report = EdaSummaryReport(
        run_id="run_synthetic_complete",
        technical_status=TechnicalStatus.COMPLETE,
        review_status=ReviewStatus.PENDING_HUMAN_REVIEW,
        is_trial_input=False,
        input_fingerprints=_sample_fingerprints(),
        safe_config=safe_cfg,
        module_executions=executions,
        corpus_stats=CorpusStatsResult(
            total_records=8,
            total_clusters=6,
            modality_presence_counts={"111": 3, "110": 2},
            text_usability_by_audio_counts={"both_usable__audio_true": 2},
            collector_status_counts={"original": {"ok": 7, "error": 1}},
            quality_flag_counts={QualityFlag.MISSING_AUDIO: 3},
            quality_flag_cluster_counts={QualityFlag.MISSING_AUDIO: 3},
            too_short_unique_count=1,
            high_non_vn_unique_count=0,
            unique_anomaly_union_count=1,
            eligibility_counts={"eda_usable": 7},
            modality_coverage_ratios={"has_audio": 0.5},
        ),
        transcript_stats=TranscriptStatsResult(
            original_char_stats=_sample_dist(base=20.0),
            edited_char_stats=_sample_dist(base=15.0),
            original_word_stats=_sample_dist(base=5.0),
            edited_word_stats=_sample_dist(base=4.0),
            cluster_rep_char_stats=_sample_dist(base=18.0),
            cluster_rep_word_stats=_sample_dist(base=4.0),
            word_segmentation_mode="whitespace",
            outlier_record_count=1,
        ),
        token_analysis=TokenAnalysisResult(
            models=[
                TokenizerModelSummary(
                    model_name="phobert_base_v2",
                    checkpoint_id="vinai/phobert-base-v2",
                    status="completed",
                    is_exact=True,
                    word_segmentation="pyvi",
                    checkpoint_max_length=256,
                    special_tokens=2,
                    deployment_eval_cap=None,
                    overflow_rates_by_threshold={
                        256: 0.25,
                        512: 0.0,
                        1024: 0.0,
                        2048: 0.0,
                    },
                    chunk_count_stats=_sample_dist(base=1.0, scale=0.1, count=7),
                    total_content_tokens=1200,
                ),
                TokenizerModelSummary(
                    model_name="bamibert",
                    checkpoint_id="Qualcomm-AI-Research/BamiBERT",
                    status="completed",
                    is_exact=True,
                    word_segmentation="none",
                    checkpoint_max_length=2048,
                    special_tokens=2,
                    deployment_eval_cap=None,
                    overflow_rates_by_threshold={
                        256: 0.25,
                        512: 0.0,
                        1024: 0.0,
                        2048: 0.0,
                    },
                    chunk_count_stats=_sample_dist(base=1.0, scale=0.0, count=7),
                    total_content_tokens=1200,
                ),
            ],
            priority_models_exact_ready=True,
            encoder_comparison_aligned=True,
            gate3_ready_for_decision=True,
            tfidf=TfidfNgramSummary(
                status="completed",
                n_input=8,
                n_usable=7,
                n_measured=7,
                n_zero_feature_docs=0,
                zero_feature_ratio=0.0,
                unigram_count_stats=tf_u,
                bigram_count_stats=tf_g,
                total_ngram_count_stats=tf_f,
                distinct_ngram_count_stats=tf_d,
                total_unigrams=round(tf_u.mean * 7),
                total_bigrams=round(tf_g.mean * 7),
                total_ngrams=round(tf_u.mean * 7) + round(tf_g.mean * 7),
            ),
            qwen3_8b=Qwen3PromptBudgetSummary(
                checkpoint_id="Qwen/Qwen3-8B",
                tokenizer_revision="main",
                status="completed",
                is_exact=True,
                native_context=32768,
                runtime_context=8192,
                reserved_output_tokens=64,
                raw_status="completed",
                n_input=8,
                n_usable=7,
                n_raw_measured=7,
                n_zero_raw=0,
                n_valid_raw=7,
                total_raw_tokens=175,
                raw_token_stats=_sample_dist(base=20.0, count=7),
                profiles=[
                    QwenPromptProfileSummary(
                        profile_name="zero_shot_proxy_v1",
                        status="completed",
                        limit_kind="native_context",
                        context_limit=32768,
                        reserved_output_tokens=64,
                        n_input=8,
                        n_usable=7,
                        n_measured=7,
                        n_zero_raw=0,
                        n_valid=7,
                        n_overflow=0,
                        overflow_rate=0.0,
                        prompt_token_stats=qw_prompt,
                        prompt_overhead_stats=SignedDistributionSummary(
                            count=7,
                            mean=20.0,
                            std=0.0,
                            min=20.0,
                            p10=20.0,
                            p25=20.0,
                            p50=20.0,
                            p75=20.0,
                            p90=20.0,
                            p95=20.0,
                            p99=20.0,
                            max=20.0,
                            iqr=0.0,
                        ),
                        required_token_stats=qw_req,
                        remaining_budget_stats=qw_rem,
                        headroom_tokens_stats=qw_headroom,
                        shortfall_tokens_stats=qw_shortfall,
                    )
                ],
            ),
        ),
        audio_stats=AudioStatsResult(
            eligible_audio_count=4,
            probed_success_count=3,
            probed_error_count=1,
            missing_or_ineligible_count=4,
            fallback_ffprobe_count=0,
            invalid_duration_count=0,
            duration_sec_stats=_sample_dist(base=5.0),
            wpm_original_stats=_sample_dist(base=120.0),
            cps_original_stats=_sample_dist(base=10.0),
            pearson_duration_char_r=0.91,
            pearson_p_value=0.01,
            spearman_duration_char_rho=0.89,
            spearman_p_value=0.02,
            outlier_count=0,
        ),
        dedup_audit=DedupAuditResult(
            tau_verify_from_phase02=0.85,
            lsh_threshold_from_phase02=0.75,
            review_lower_bound=0.75,
            total_multi_clusters=2,
            total_intra_cluster_pairs=2,
            chaining_suspected_cluster_count=0,
            mandatory_review_cluster_count=1,
            intercluster_variant_count=6,
            intercluster_cluster_count=5,
            theoretical_inter_pairs=15,
            indel_pruned_pairs=10,
            computed_inter_pairs=5,
            inter_scan_mode="exact_full",
            inter_coverage_ratio=1.0,
            lower_band_pair_count=1,
            suspected_missed_pair_count=0,
        ),
        category_audit=CategoryAuditResult(
            category_audit_status=CategoryAuditStatus.CONFIRMED_UNAVAILABLE_IN_SOURCE,
            existing_category_enabled_phase02=False,
            manifest_probed=True,
            probe_record_count=8,
            candidate_column_count=0,
            coverage_ratio=None,
            distinct_category_count=None,
            imbalance_ratio=None,
            gini_coefficient=None,
            eligible_labeled_multi_cluster_count=0,
            intra_cluster_consistency=None,
            recommended_rq1_action="mark_na_and_narrow_rq1",
        ),
        asr_analysis=AsrAnalysisResult(
            paired_transcript_count=5,
            # Cho phép giá trị CER proxy / WER proxy / length_ratio > 1.0
            cer_proxy_stats=_sample_dist(base=0.1, scale=0.25),
            wer_proxy_stats=_sample_dist(base=0.2, scale=0.2),
            length_ratio_stats=_sample_dist(base=0.8, scale=0.35),
            cer_stratum_counts={"clean_or_near_exact": 2, "extreme_or_rewrite": 1},
            extreme_length_ratio_count=1,
            repetition_diff_median=0.05,
            non_vn_diff_median=0.0,
            template_candidate_count=0,
            is_screening_signal_only=True,
        ),
        topic_discovery=TopicDiscoveryResult(
            total_clusters_input=6,
            clusters_used=5,
            clusters_excluded=1,
            exclusion_reasons={
                "no_usable_text": 1,
                "below_min_char_length": 0,
                "empty_after_template_removal": 0,
            },
            k_values_evaluated=[2, 3],
            k_values_skipped=[6],
            stability_method="hungarian_linear_sum_assignment",
            k_metrics=[
                TopicKMetrics(
                    k=2,
                    kmeans_silhouette=0.45,
                    nmf_reconstruction_error=1.2,
                    kmeans_stability_hungarian=0.88,
                    nmf_stability_hungarian=0.82,
                    min_cluster_size=2,
                    max_cluster_size=3,
                )
            ],
            taxonomy_frozen=False,
        ),
        warnings=["Synthetic test warning without any raw paths."],
    )
    return report, cfg_sha


def test_summary_report_roundtrip_all_6_category_states_and_zero_vs_unrun(
    tmp_repo: Path,
) -> None:
    """Round-trip JSON cả báo cáo `complete` và `partial`; kiểm chứng đủ 6 enum Category và `count=0`."""
    complete_report, cfg_sha = _build_complete_report(tmp_repo)
    raw_json = complete_report.model_dump_json()
    restored = EdaSummaryReport.model_validate_json(raw_json)
    assert restored == complete_report
    # Đảm bảo sentinel path bí mật trong `local_path` không lọt vào safe snapshot JSON
    assert "private_machine_secret" not in raw_json
    assert "phobert_sentinel" not in raw_json
    assert restored.asr_analysis is not None
    assert restored.asr_analysis.cer_proxy_stats is not None
    assert restored.asr_analysis.cer_proxy_stats.max > 1.0

    # Kiểm tra RunMetadata và EdaOutputManifest hợp lệ
    run_meta = RunMetadata(
        run_id=complete_report.run_id,
        started_at_utc=datetime(2026, 12, 17, 9, 0, tzinfo=UTC),
        completed_at_utc=datetime(2026, 12, 17, 9, 1, tzinfo=UTC),
        seed=42,
        git_commit="87fb777",
        input_fingerprints=complete_report.input_fingerprints,
        safe_config=complete_report.safe_config,
        config_snapshot_sha256=cfg_sha,
        module_executions=complete_report.module_executions,
    )
    manifest = EdaOutputManifest(
        run_id=complete_report.run_id,
        technical_status=TechnicalStatus.COMPLETE,
        review_status=ReviewStatus.PENDING_HUMAN_REVIEW,
        input_fingerprints=complete_report.input_fingerprints,
        config_snapshot_sha256=cfg_sha,
        artifacts=[
            ManifestArtifactItem(
                relative_path="eda_summary.json",
                sha256=HEX_D,
                bytes=1024,
                kind="summary",
                sensitivity="public_aggregate",
            )
        ],
    )
    assert EdaOutputManifest.model_validate_json(manifest.model_dump_json()) == manifest
    assert run_meta.seed == 42

    # Kiểm tra báo cáo `partial` phân biệt module chưa chạy (None) vs đã chạy với count=0
    safe_cfg, _ = _sample_safe_config(tmp_repo)
    partial_execs = [
        ModuleExecutionRecord(
            module_name="asr_analysis",
            status=ModuleRunState.COMPLETED,
            duration_sec=0.01,
        )
    ] + [
        ModuleExecutionRecord(
            module_name=name,  # type: ignore[arg-type]
            status=ModuleRunState.NOT_RUN,
            reason="not_selected_for_partial_run",
        )
        for name in CANONICAL_ANALYSIS_MODULES
        if name != "asr_analysis"
    ]
    partial_report = EdaSummaryReport(
        run_id="run_synthetic_partial",
        technical_status=TechnicalStatus.PARTIAL,
        review_status=ReviewStatus.PENDING_HUMAN_REVIEW,
        is_trial_input=True,
        input_fingerprints=_sample_fingerprints(is_trial_input=True),
        safe_config=safe_cfg,
        module_executions=partial_execs,
        asr_analysis=AsrAnalysisResult(
            paired_transcript_count=0,
            cer_proxy_stats=None,
            wer_proxy_stats=None,
            length_ratio_stats=None,
            cer_stratum_counts={},
            extreme_length_ratio_count=0,
            repetition_diff_median=None,
            non_vn_diff_median=None,
            template_candidate_count=0,
        ),
        corpus_stats=None,
    )
    restored_partial = EdaSummaryReport.model_validate_json(
        partial_report.model_dump_json()
    )
    assert restored_partial.corpus_stats is None
    assert restored_partial.asr_analysis is not None
    assert restored_partial.asr_analysis.paired_transcript_count == 0

    # Đủ 6 giá trị enum CategoryAuditStatus
    all_states = [s.value for s in CategoryAuditStatus]
    assert all_states == [
        "not_probed",
        "manifest_missing",
        "candidate_found",
        "confirmed_unavailable_in_source",
        "available_low_quality",
        "available_usable",
    ]
    for status in CategoryAuditStatus:
        is_available = status in {
            CategoryAuditStatus.AVAILABLE_LOW_QUALITY,
            CategoryAuditStatus.AVAILABLE_USABLE,
        }
        is_probed = status in {
            CategoryAuditStatus.CANDIDATE_FOUND,
            CategoryAuditStatus.CONFIRMED_UNAVAILABLE_IN_SOURCE,
            CategoryAuditStatus.AVAILABLE_LOW_QUALITY,
            CategoryAuditStatus.AVAILABLE_USABLE,
        }
        cat = CategoryAuditResult(
            category_audit_status=status,
            existing_category_enabled_phase02=is_available,
            manifest_probed=is_probed,
            probe_record_count=8 if is_probed else 0,
            candidate_column_count=1
            if status == CategoryAuditStatus.CANDIDATE_FOUND
            else 0,
            coverage_ratio=0.9 if is_available else None,
            distinct_category_count=4 if is_available else None,
            imbalance_ratio=2.5 if is_available else None,
            gini_coefficient=0.2 if is_available else None,
            eligible_labeled_multi_cluster_count=2 if is_available else 0,
            intra_cluster_consistency=1.0 if is_available else None,
            recommended_rq1_action="audit" if is_available else "check_gate1",
        )
        assert cat.category_audit_status == status


def test_schemas_reject_nan_inf_negative_bad_hashes_and_contradictions(
    tmp_repo: Path,
) -> None:
    """Chặn NaN/Inf, số đếm âm, SHA-256 sai, trạng thái mâu thuẫn và trường lạ."""
    complete_report, _ = _build_complete_report(tmp_repo)

    # NaN / Inf bị Pydantic allow_inf_nan=False chặn
    with pytest.raises(ValidationError):
        AsrAnalysisResult(
            paired_transcript_count=1,
            repetition_diff_median=math.nan,
            template_candidate_count=0,
            extreme_length_ratio_count=0,
        )
    with pytest.raises(ValidationError):
        AsrAnalysisResult(
            paired_transcript_count=1,
            non_vn_diff_median=math.inf,
            template_candidate_count=0,
            extreme_length_ratio_count=0,
        )

    # Số đếm âm và hash lỗi
    with pytest.raises(ValidationError):
        CorpusStatsResult(
            total_records=-1,
            total_clusters=0,
            too_short_unique_count=0,
            high_non_vn_unique_count=0,
            unique_anomaly_union_count=0,
        )
    with pytest.raises(ValidationError, match="64-character"):
        InputFingerprints(
            processed_summary_sha256="xyz" * 10,
            processed_records_sha256=HEX_B,
            interim_meta_sha256=HEX_C,
            phase02_schema_version="1.0.0",
            phase02_total_records=1,
            phase02_from_interim=False,
            is_trial_input=False,
        )

    # Trường lạ (extra="forbid")
    payload = complete_report.model_dump(mode="python")
    payload["unexpected_extra_field"] = 123
    with pytest.raises(ValidationError):
        EdaSummaryReport.model_validate(payload)

    # Trạng thái mâu thuẫn 1: complete nhưng có module chưa chạy / failed
    bad_execs = list(complete_report.module_executions)
    bad_execs[-1] = ModuleExecutionRecord(
        module_name="topic_discovery",
        status=ModuleRunState.NOT_RUN,
        reason="not_selected_for_partial_run",
    )
    with pytest.raises(ValidationError, match="technical_status='complete'"):
        EdaSummaryReport.model_validate(
            {
                **complete_report.model_dump(mode="python"),
                "module_executions": [m.model_dump(mode="python") for m in bad_execs],
                "topic_discovery": None,
            }
        )

    # Trạng thái mâu thuẫn 2: failed nhưng review_status = approved
    with pytest.raises(ValidationError, match="approved"):
        EdaSummaryReport.model_validate(
            {
                **complete_report.model_dump(mode="python"),
                "technical_status": TechnicalStatus.FAILED,
                "review_status": ReviewStatus.APPROVED,
                "module_executions": [
                    {
                        "module_name": m.module_name,
                        "status": ModuleRunState.FAILED
                        if m.module_name == "topic_discovery"
                        else m.status,
                        "duration_sec": 0.1,
                        "reason": "synthetic_error"
                        if m.module_name == "topic_discovery"
                        else None,
                    }
                    for m in complete_report.module_executions
                ],
                "topic_discovery": None,
            }
        )

    # Trạng thái mâu thuẫn 3: gate3_ready_for_decision=True khi priority_models_exact_ready=False
    with pytest.raises(ValidationError, match="priority_models_exact_ready"):
        TokenAnalysisResult(
            models=[],
            priority_models_exact_ready=False,
            gate3_ready_for_decision=True,
        )

    # Rò rỉ đường dẫn cá nhân trong warnings bị chặn
    with pytest.raises(ValidationError, match="must not contain local machine"):
        EdaSummaryReport.model_validate(
            {
                **complete_report.model_dump(mode="python"),
                "warnings": ["File at C:\\Users\\alice\\secret.txt"],
            }
        )


def test_json_schema_draft202012_determinism_sync_and_pydantic_only_invariants(
    tmp_repo: Path,
) -> None:
    """Kiểm tra JSON Schema Draft 2020-12, đồng bộ file tracked và bất biến Pydantic."""
    generated = export_eda_report_json_schema()
    assert generated["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    jsonschema.Draft202012Validator.check_schema(generated)

    # Hai lần xuất vào thư mục schemas của tmp_repo cho byte giống hệt nhau
    out_a = tmp_repo / "schemas" / "a.schema.json"
    out_b = tmp_repo / "schemas" / "b.schema.json"
    export_eda_report_json_schema(out_a, repo_root=tmp_repo)
    export_eda_report_json_schema(out_b, repo_root=tmp_repo)
    assert out_a.read_bytes() == out_b.read_bytes()

    # Khớp 100% với file tracked `schemas/eda_report.schema.json`
    tracked_schema = REPO_ROOT / "schemas" / "eda_report.schema.json"
    assert tracked_schema.is_file(), (
        "schemas/eda_report.schema.json must exist in repo."
    )
    assert tracked_schema.read_bytes() == out_a.read_bytes()

    validator = jsonschema.Draft202012Validator(generated)
    complete_report, _ = _build_complete_report(tmp_repo)
    valid_json = json.loads(complete_report.model_dump_json())
    validator.validate(valid_json)

    # Payload sai cấu trúc (thiếu trường bắt buộc / kiểu sai) bị JSON Schema từ chối
    invalid_json: dict[str, Any] = dict(valid_json)
    invalid_json.pop("run_id")
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(invalid_json)

    # Giới hạn của JSON Schema: bất biến liên trường `total_clusters_input == used + excluded`
    # qua được JSON Schema validator nhưng bị Pydantic model_validator chặn ngay.
    broken_cross = json.loads(complete_report.model_dump_json())
    broken_cross["topic_discovery"]["clusters_used"] = 999
    validator.validate(broken_cross)
    with pytest.raises(ValidationError, match="total_clusters_input"):
        EdaSummaryReport.model_validate(broken_cross)


def test_schema_export_path_guard_rejects_bad_paths_and_simulated_redirects(
    tmp_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kiểm tra độc lập OS: chặn đường dẫn thoát `schemas/`, cấm ghi đè Phase 02 và chặn chuyển hướng `schemas/`."""
    # Cấm ghi ra ngoài schemas/ hoặc ghi đè preprocessed_record.schema.json
    for bad_path in (
        "../outside.schema.json",
        "data/processed/bad.json",
        "vov_data_collector/data/bad.json",
        "schemas/not_json.txt",
        "schemas/preprocessed_record.schema.json",
        "\\\\server\\share\\bad.json",
        "C:/temp/bad.json",
    ):
        with pytest.raises(ValueError):
            export_eda_report_json_schema(bad_path, repo_root=tmp_repo)

    resolved_root = tmp_repo.resolve(strict=False)
    scripts_target = (resolved_root / "scripts").resolve(strict=False)
    scripts_target.mkdir(exist_ok=True)
    outside_target = (tmp_path / "outside_schemas").resolve(strict=False)
    outside_target.mkdir(exist_ok=True)
    schemas_anchor = resolved_root / "schemas"
    schemas_sub = resolved_root / "schemas" / "sub"

    for fake_target in (scripts_target, outside_target):
        for redirect_src, out_arg in (
            (schemas_anchor, "schemas/eda_report.schema.json"),
            (schemas_sub, "schemas/sub/eda_report.schema.json"),
        ):

            def _fake_resolve(
                path: Path,
                _src: Path = redirect_src,
                _dst: Path = fake_target,
            ) -> Path:
                real = path.resolve(strict=False)
                if real == _src:
                    return _dst
                return real

            monkeypatch.setattr(schemas, "_resolve_path", _fake_resolve)
            with pytest.raises(ValueError):
                export_eda_report_json_schema(out_arg, repo_root=tmp_repo)
    assert not (scripts_target / "eda_report.schema.json").exists()
    assert not (outside_target / "eda_report.schema.json").exists()


def test_schema_export_blocks_real_symlink_in_and_out_of_repo(
    tmp_repo: Path, tmp_path: Path, make_dir_link: Callable[[Path, Path], None]
) -> None:
    """Chặn symlink/junction thật của `schemas/` trỏ ra ngoài repo hoặc trỏ sang `scripts/`."""
    outside = tmp_path / "outside_schemas"
    outside.mkdir()
    shutil.rmtree(tmp_repo / "schemas")
    make_dir_link(tmp_repo / "schemas", outside)
    with pytest.raises(ValueError):
        export_eda_report_json_schema(
            "schemas/eda_report.schema.json", repo_root=tmp_repo
        )

    in_repo_scripts = tmp_repo / "scripts"
    in_repo_scripts.mkdir(exist_ok=True)
    (tmp_repo / "schemas").unlink()
    make_dir_link(tmp_repo / "schemas", in_repo_scripts)
    with pytest.raises(ValueError):
        export_eda_report_json_schema(
            "schemas/eda_report.schema.json", repo_root=tmp_repo
        )
    assert not (in_repo_scripts / "eda_report.schema.json").exists()


def test_category_audit_result_invariants_all_six_statuses() -> None:
    """Kiểm chứng đủ 6 trạng thái Gate 1 (dương & âm): ngăn kết luận thiếu bằng chứng probe."""
    # 1. not_probed & manifest_missing: manifest_probed=False, count=0, metrics=None
    for status in (
        CategoryAuditStatus.NOT_PROBED,
        CategoryAuditStatus.MANIFEST_MISSING,
    ):
        ok = CategoryAuditResult(
            category_audit_status=status,
            existing_category_enabled_phase02=False,
            manifest_probed=False,
            probe_record_count=0,
            candidate_column_count=0,
            eligible_labeled_multi_cluster_count=0,
            recommended_rq1_action="probe_manifest_required",
        )
        assert ok.category_audit_status == status

        for bad_kwargs in (
            {"manifest_probed": True, "probe_record_count": 0},
            {"manifest_probed": True, "probe_record_count": 8},
            {"manifest_probed": False, "probe_record_count": 8},
            {"manifest_probed": False, "candidate_column_count": 1},
            {"coverage_ratio": 0.5},
        ):
            payload = ok.model_dump(mode="python") | bad_kwargs
            with pytest.raises(ValidationError):
                CategoryAuditResult.model_validate(payload)

    # 2. candidate_found: bắt buộc đã probe > 0 và có >= 1 cột ứng viên
    cand_ok = CategoryAuditResult(
        category_audit_status=CategoryAuditStatus.CANDIDATE_FOUND,
        existing_category_enabled_phase02=False,
        manifest_probed=True,
        probe_record_count=8,
        candidate_column_count=1,
        eligible_labeled_multi_cluster_count=0,
        recommended_rq1_action="review_candidate_column",
    )
    for bad_kwargs in (
        {"manifest_probed": False, "probe_record_count": 0},
        {"probe_record_count": 0},
        {"candidate_column_count": 0},
        {"distinct_category_count": 3},
    ):
        with pytest.raises(ValidationError):
            CategoryAuditResult.model_validate(
                cand_ok.model_dump(mode="python") | bad_kwargs
            )

    # 3. confirmed_unavailable_in_source: bắt buộc đã probe > 0 và 0 cột ứng viên
    unavail_ok = CategoryAuditResult(
        category_audit_status=CategoryAuditStatus.CONFIRMED_UNAVAILABLE_IN_SOURCE,
        existing_category_enabled_phase02=False,
        manifest_probed=True,
        probe_record_count=8,
        candidate_column_count=0,
        eligible_labeled_multi_cluster_count=0,
        recommended_rq1_action="mark_na_and_narrow_rq1",
    )
    for bad_kwargs in (
        {"manifest_probed": False, "probe_record_count": 0},
        {"manifest_probed": True, "probe_record_count": 0},
        {"candidate_column_count": 1},
        {"coverage_ratio": 0.0},
    ):
        with pytest.raises(ValidationError):
            CategoryAuditResult.model_validate(
                unavail_ok.model_dump(mode="python") | bad_kwargs
            )

    # 4. available_low_quality & available_usable: cần Phase 02 đã bật; không bắt buộc probe lại manifest
    for avail_status in (
        CategoryAuditStatus.AVAILABLE_LOW_QUALITY,
        CategoryAuditStatus.AVAILABLE_USABLE,
    ):
        avail_without_reprobe = CategoryAuditResult(
            category_audit_status=avail_status,
            existing_category_enabled_phase02=True,
            manifest_probed=False,
            probe_record_count=0,
            candidate_column_count=0,
            coverage_ratio=0.9,
            distinct_category_count=4,
            imbalance_ratio=2.5,
            gini_coefficient=0.2,
            eligible_labeled_multi_cluster_count=2,
            intra_cluster_consistency=0.95,
            recommended_rq1_action="audit_existing_labels",
        )
        assert avail_without_reprobe.manifest_probed is False

        avail_with_probe = CategoryAuditResult.model_validate(
            avail_without_reprobe.model_dump(mode="python")
            | {"manifest_probed": True, "probe_record_count": 8}
        )
        assert avail_with_probe.probe_record_count == 8

        for bad_kwargs in (
            {"existing_category_enabled_phase02": False},
            {"manifest_probed": False, "probe_record_count": 8},
            {"manifest_probed": True, "probe_record_count": 0},
            {
                "eligible_labeled_multi_cluster_count": 0,
                "intra_cluster_consistency": 0.5,
            },
        ):
            with pytest.raises(ValidationError):
                CategoryAuditResult.model_validate(
                    avail_without_reprobe.model_dump(mode="python") | bad_kwargs
                )


def test_report_trial_input_consistency_and_not_run_reason_required(
    tmp_repo: Path,
) -> None:
    """`is_trial_input` phải khớp hai chiều với `input_fingerprints`; `not_run` cần `reason` sạch."""
    complete_report, _ = _build_complete_report(tmp_repo)
    base_payload = complete_report.model_dump(mode="python")

    # Mismatch 1: report=True, fingerprints=False -> từ chối
    with pytest.raises(ValidationError, match="is_trial_input"):
        EdaSummaryReport.model_validate(base_payload | {"is_trial_input": True})

    # Mismatch 2: report=False, fingerprints=True -> từ chối
    with pytest.raises(ValidationError, match="is_trial_input"):
        EdaSummaryReport.model_validate(
            base_payload
            | {
                "input_fingerprints": _sample_fingerprints(
                    is_trial_input=True
                ).model_dump(mode="python")
            }
        )

    # Cả hai True -> hợp lệ (nhưng trial input không thể mang gate3_ready_for_decision=True)
    both_true = EdaSummaryReport.model_validate(
        base_payload
        | {
            "is_trial_input": True,
            "input_fingerprints": _sample_fingerprints(is_trial_input=True).model_dump(
                mode="python"
            ),
            "token_analysis": base_payload["token_analysis"]
            | {"gate3_ready_for_decision": False},
        }
    )
    assert both_true.is_trial_input is True

    # ModuleExecutionRecord với status='not_run' bắt buộc có reason sạch
    for bad_reason in (None, "", "   ", "C:\\Users\\alice\\secret"):
        with pytest.raises(ValidationError):
            ModuleExecutionRecord(
                module_name="topic_discovery",
                status=ModuleRunState.NOT_RUN,
                reason=bad_reason,
            )


def test_manifest_artifact_manual_review_sensitivity_and_path_rules(
    tmp_repo: Path,
) -> None:
    """Mọi artifact loại `manual_review` hoặc nằm dưới `manual_review/` bắt buộc `local_only_sensitive`."""
    _, cfg_sha = _sample_safe_config(tmp_repo)

    # Hợp lệ: manual_review nằm đúng thư mục và mang sensitivity=local_only_sensitive
    ok_lower = ManifestArtifactItem(
        relative_path="manual_review/sample.csv",
        sha256=HEX_A,
        bytes=120,
        kind="manual_review",
        sensitivity="local_only_sensitive",
    )
    assert ok_lower.relative_path == "manual_review/sample.csv"

    ok_upper_win = ManifestArtifactItem(
        relative_path="MANUAL_REVIEW\\Sample.csv",
        sha256=HEX_A,
        bytes=120,
        kind="manual_review",
        sensitivity="local_only_sensitive",
    )
    assert ok_upper_win.relative_path == "MANUAL_REVIEW/Sample.csv"

    # Hợp lệ: bảng tổng hợp thông thường ngoài manual_review/
    ok_agg = ManifestArtifactItem(
        relative_path="tables/manual_review_counts.csv",
        sha256=HEX_B,
        bytes=64,
        kind="table",
        sensitivity="public_aggregate",
    )
    assert ok_agg.sensitivity == "public_aggregate"

    # Ca âm: manual_review nhưng gắn public_aggregate -> bị chặn cả ở Item và EdaOutputManifest
    with pytest.raises(ValidationError, match="local_only_sensitive"):
        ManifestArtifactItem(
            relative_path="manual_review/sample.csv",
            sha256=HEX_A,
            bytes=100,
            kind="manual_review",
            sensitivity="public_aggregate",
        )
    with pytest.raises(ValidationError, match="local_only_sensitive"):
        EdaOutputManifest(
            run_id="run_test",
            technical_status=TechnicalStatus.COMPLETE,
            review_status=ReviewStatus.PENDING_HUMAN_REVIEW,
            input_fingerprints=_sample_fingerprints(),
            config_snapshot_sha256=cfg_sha,
            artifacts=[
                {
                    "relative_path": "manual_review/sample.csv",
                    "sha256": HEX_A,
                    "bytes": 100,
                    "kind": "manual_review",
                    "sensitivity": "public_aggregate",
                }
            ],
        )

    # Ca âm: nằm trong manual_review/ (không phân biệt hoa/thường, dấu \, prefix ./ hoặc thư mục con) nhưng dùng kind khác và public_aggregate
    for bad_path, bad_kind in (
        ("MANUAL_REVIEW\\sample.csv", "table"),
        ("./manual_review/nested/a.csv", "report"),
        ("sub/manual_review/a.csv", "table"),
    ):
        with pytest.raises(ValidationError, match="local_only_sensitive"):
            ManifestArtifactItem(
                relative_path=bad_path,
                sha256=HEX_A,
                bytes=100,
                kind=bad_kind,  # type: ignore[arg-type]
                sensitivity="public_aggregate",
            )

    # Ca âm: kind=manual_review nhưng nằm ngoài thư mục manual_review/
    for wrong_dir in (
        "tables/sample.csv",
        "manual_review_extra/sample.csv",
        "sample.csv",
    ):
        with pytest.raises(ValidationError, match="manual_review/"):
            ManifestArtifactItem(
                relative_path=wrong_dir,
                sha256=HEX_A,
                bytes=100,
                kind="manual_review",
                sensitivity="local_only_sensitive",
            )


def test_schema_export_atomic_write_preserves_prior_on_error(
    tmp_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Giả lập lỗi lúc `os.replace`: bản hợp lệ trước đó vẫn còn nguyên và dọn sạch tệp `.tmp`."""
    target = tmp_repo / "schemas" / "eda_report.schema.json"
    sentinel_bytes = b'{"prior": "valid_schema"}\n'
    target.write_bytes(sentinel_bytes)

    def _fail_replace(src: Any, dst: Any) -> None:
        raise OSError("Simulated os.replace failure on Windows")

    monkeypatch.setattr(schemas.os, "replace", _fail_replace)
    with pytest.raises(OSError, match="Simulated os.replace failure"):
        export_eda_report_json_schema(target, repo_root=tmp_repo)

    # Bản hợp lệ trước đó vẫn còn nguyên vẹn và tệp .tmp đã được dọn sạch
    assert target.read_bytes() == sentinel_bytes
    leftover_tmps = list((tmp_repo / "schemas").glob("*.tmp"))
    assert leftover_tmps == []


def test_schema_v1_1_reads_legacy_v1_0_json_and_validates_step05_extensions(
    tmp_repo: Path,
) -> None:
    """Đảm bảo tương thích ngược khi đọc JSON `1.0.0` và kiểm định các model mới của Step 05 v2."""
    complete_report, _ = _build_complete_report(tmp_repo)
    legacy_payload = json.loads(complete_report.model_dump_json())
    legacy_payload["eda_schema_version"] = "1.0.0"
    legacy_payload["safe_config"].pop("tfidf_token_analysis", None)
    legacy_payload["safe_config"].pop("qwen3_8b_token_analysis", None)
    legacy_payload["token_analysis"].pop("tfidf", None)
    legacy_payload["token_analysis"].pop("qwen3_8b", None)
    legacy_payload["token_analysis"].pop("encoder_comparison_aligned", None)
    legacy_payload["token_analysis"]["priority_models_exact_ready"] = False
    legacy_payload["token_analysis"]["gate3_ready_for_decision"] = False

    restored_legacy = EdaSummaryReport.model_validate_json(json.dumps(legacy_payload))
    assert restored_legacy.eda_schema_version == "1.0.0"
    assert restored_legacy.safe_config.tfidf_token_analysis is None
    assert restored_legacy.safe_config.qwen3_8b_token_analysis is None
    assert restored_legacy.token_analysis is not None
    assert restored_legacy.token_analysis.tfidf is None
    assert restored_legacy.token_analysis.qwen3_8b is None

    # Kiểm định SignedDistributionSummary cho phép số âm nhưng DistributionSummary không nhận bất biến sai
    signed = SignedDistributionSummary(
        count=3,
        mean=-1.0,
        std=1.0,
        min=-2.0,
        p10=-1.8,
        p25=-1.5,
        p50=-1.0,
        p75=-0.5,
        p90=-0.2,
        p95=-0.1,
        p99=-0.02,
        max=0.0,
        iqr=1.0,
    )
    assert signed.min == -2.0

    # TokenizerModelSummary skipped cấm total_content_tokens != 0 hoặc rate != None
    with pytest.raises(ValidationError):
        TokenizerModelSummary(
            model_name="phobert_base_v2",
            checkpoint_id="vinai/phobert-base-v2",
            status="skipped",
            skip_reason="missing_local_path",
            is_exact=True,
            word_segmentation="pyvi",
            checkpoint_max_length=256,
            special_tokens=2,
            overflow_rates_by_threshold={256: 0.0},
            chunk_count_stats=None,
            total_content_tokens=0,
        )

    # gate3_ready_for_decision=True bị từ chối khi encoder_comparison_aligned=False (ngay cả khi đủ 2 encoder)
    with pytest.raises(ValidationError, match="encoder_comparison_aligned"):
        TokenAnalysisResult(
            models=[
                complete_report.token_analysis.models[0],  # type: ignore[union-attr]
                complete_report.token_analysis.models[1],  # type: ignore[union-attr]
            ],
            priority_models_exact_ready=True,
            encoder_comparison_aligned=False,
            gate3_ready_for_decision=True,
        )


def test_rev01_gate3_and_tfidf_qwen_distribution_invariants(tmp_repo: Path) -> None:
    """Rev 01 P1-3/P1-4/P1-5: khóa bất biến Gate 3, TF-IDF ratio/count, Qwen budget và phân bố."""
    # 1. TokenAnalysisResult rỗng / thiếu BamiBERT / aligned=None bị từ chối nếu priority_models_exact_ready hoặc gate3 True
    for bad_token_res in (
        {
            "models": [],
            "priority_models_exact_ready": True,
            "encoder_comparison_aligned": True,
            "gate3_ready_for_decision": True,
        },
        {
            "models": [],
            "priority_models_exact_ready": True,
            "encoder_comparison_aligned": None,
            "gate3_ready_for_decision": True,
        },
        {
            "models": [
                TokenizerModelSummary(
                    model_name="phobert_base_v2",
                    checkpoint_id="vinai/phobert-base-v2",
                    status="completed",
                    is_exact=True,
                    word_segmentation="pyvi",
                    checkpoint_max_length=256,
                    special_tokens=2,
                    overflow_rates_by_threshold={256: 0.0},
                    chunk_count_stats=_sample_dist(base=1.0, scale=0.1),
                    total_content_tokens=100,
                )
            ],
            "priority_models_exact_ready": True,
            "encoder_comparison_aligned": True,
            "gate3_ready_for_decision": True,
        },
    ):
        with pytest.raises(ValidationError):
            TokenAnalysisResult(**bad_token_res)

    # 2. EdaSummaryReport với is_trial_input=True mà gate3_ready_for_decision=True bị từ chối
    complete_report, _ = _build_complete_report(tmp_repo)
    trial_payload = json.loads(complete_report.model_dump_json())
    trial_payload["is_trial_input"] = True
    trial_payload["input_fingerprints"]["is_trial_input"] = True
    with pytest.raises(ValidationError):
        EdaSummaryReport.model_validate(trial_payload)

    # 3. DistributionSummary mean > max hoặc IQR != p75 - p25 bị từ chối
    bad_dist_data = _sample_dist(base=10.0).model_dump()
    with pytest.raises(ValidationError):
        DistributionSummary(**(bad_dist_data | {"mean": 999.0}))
    with pytest.raises(ValidationError):
        DistributionSummary(**(bad_dist_data | {"iqr": 999.0}))

    # 4. TfidfNgramSummary tỷ lệ 1.0 với 0/7 hoặc stats count=8 != n_measured=7 bị từ chối
    dist7 = _sample_dist(base=10.0, count=7)
    dist7_total = _sample_dist(base=20.0, count=7)
    assert dist7.count == 7
    with pytest.raises(ValidationError):
        TfidfNgramSummary(
            status="completed",
            n_input=8,
            n_usable=7,
            n_measured=7,
            n_zero_feature_docs=0,
            zero_feature_ratio=1.0,
            unigram_count_stats=dist7,
            bigram_count_stats=dist7,
            total_ngram_count_stats=dist7_total,
            distinct_ngram_count_stats=dist7,
            total_unigrams=round(dist7.mean * 7),
            total_bigrams=round(dist7.mean * 7),
            total_ngrams=round(dist7.mean * 7) * 2,
        )
    dist8 = DistributionSummary(
        **(_sample_dist(base=10.0, count=7).model_dump() | {"count": 8})
    )
    with pytest.raises(ValidationError):
        TfidfNgramSummary(
            status="completed",
            n_input=8,
            n_usable=7,
            n_measured=7,
            n_zero_feature_docs=0,
            zero_feature_ratio=0.0,
            unigram_count_stats=dist8,
            bigram_count_stats=dist7,
            total_ngram_count_stats=dist7_total,
            distinct_ngram_count_stats=dist7,
            total_unigrams=round(dist7.mean * 7),
            total_bigrams=round(dist7.mean * 7),
            total_ngrams=round(dist7.mean * 7) * 2,
        )

    # 5. QwenPromptProfileSummary overflow_rate=1.0 với 0/7 hoặc lệch đại số budget bị từ chối
    prompt_dist = _sample_dist(base=40.0, count=7)
    req_dist = _sample_dist(base=104.0, count=7)
    rem_mean = 32768.0 - req_dist.mean
    rem_dist = SignedDistributionSummary(
        count=7,
        mean=rem_mean,
        std=req_dist.std,
        min=32768.0 - req_dist.max,
        p10=32768.0 - req_dist.p90,
        p25=32768.0 - req_dist.p75,
        p50=32768.0 - req_dist.p50,
        p75=32768.0 - req_dist.p25,
        p90=32768.0 - req_dist.p10,
        p95=32768.0 - req_dist.min - 0.5,
        p99=32768.0 - req_dist.min - 0.1,
        max=32768.0 - req_dist.min,
        iqr=req_dist.iqr,
    )
    zero_dist = DistributionSummary(
        count=7,
        mean=0.0,
        std=0.0,
        min=0.0,
        p10=0.0,
        p25=0.0,
        p50=0.0,
        p75=0.0,
        p90=0.0,
        p95=0.0,
        p99=0.0,
        max=0.0,
        iqr=0.0,
    )
    overhead_ok = SignedDistributionSummary(
        count=7,
        mean=20.0,
        std=0.0,
        min=20.0,
        p10=20.0,
        p25=20.0,
        p50=20.0,
        p75=20.0,
        p90=20.0,
        p95=20.0,
        p99=20.0,
        max=20.0,
        iqr=0.0,
    )
    with pytest.raises(ValidationError):
        QwenPromptProfileSummary(
            profile_name="zero_shot_proxy_v1",
            status="completed",
            limit_kind="native_context",
            context_limit=32768,
            reserved_output_tokens=64,
            n_input=8,
            n_usable=7,
            n_measured=7,
            n_zero_raw=0,
            n_valid=7,
            n_overflow=0,
            overflow_rate=1.0,
            prompt_token_stats=prompt_dist,
            prompt_overhead_stats=overhead_ok,
            required_token_stats=req_dist,
            remaining_budget_stats=rem_dist,
            headroom_tokens_stats=_sample_dist(base=32650.0),
            shortfall_tokens_stats=zero_dist,
        )

    # 6. Qwen3PromptBudgetSummary khóa danh tính & native_context=32768
    with pytest.raises(ValidationError):
        Qwen3PromptBudgetSummary(
            checkpoint_id="xlm-roberta-base",
            tokenizer_revision="main",
            status="skipped",
            skip_reason="disabled_in_config",
            is_exact=True,
            native_context=32768,
            reserved_output_tokens=64,
            raw_status="skipped",
            raw_skip_reason="disabled_in_config",
            n_input=8,
            n_usable=7,
            n_raw_measured=0,
            n_zero_raw=0,
            n_valid_raw=0,
        )
    with pytest.raises(ValidationError):
        Qwen3PromptBudgetSummary(
            checkpoint_id="Qwen/Qwen3-8B",
            tokenizer_revision="main",
            status="skipped",
            skip_reason="disabled_in_config",
            is_exact=True,
            native_context=65536,  # type: ignore[arg-type]
            reserved_output_tokens=64,
            raw_status="skipped",
            raw_skip_reason="disabled_in_config",
            n_input=8,
            n_usable=7,
            n_raw_measured=0,
            n_zero_raw=0,
            n_valid_raw=0,
        )


def test_rev02_schema_zero_measured_and_gate3_core_digest_locks(
    tmp_repo: Path,
) -> None:
    """Rev 02 P1-4/P1-5: chặn completed khi n_measured=0 và siết bằng chứng digest lõi Gate 3."""
    with pytest.raises(ValidationError):
        TfidfNgramSummary(
            status="completed",
            n_input=3,
            n_usable=0,
            n_measured=0,
            n_zero_feature_docs=0,
            zero_feature_ratio=None,
        )
    with pytest.raises(ValidationError):
        Qwen3PromptBudgetSummary(
            checkpoint_id="Qwen/Qwen3-8B",
            tokenizer_revision="main",
            status="completed",
            is_exact=True,
            native_context=32768,
            reserved_output_tokens=64,
            raw_status="completed",
            n_input=3,
            n_usable=0,
            n_raw_measured=0,
            n_zero_raw=0,
            n_valid_raw=0,
        )

    # EdaSummaryReport với gate3_ready_for_decision=True phải bị từ chối nếu thiếu *.core_resource_sha256 hoặc thiếu expected_processed_records_sha256
    report, _ = _build_complete_report(tmp_repo)
    raw_report = report.model_dump(mode="python")
    # Kiểm tra thiếu expected_processed_records_sha256 trong safe_config bị chặn
    bad_no_proc = dict(raw_report)
    bad_no_proc["safe_config"] = dict(raw_report["safe_config"]) | {
        "expected_processed_records_sha256": None
    }
    with pytest.raises(ValidationError):
        EdaSummaryReport.model_validate(bad_no_proc)

    # Trùng *.core_resource_sha256 giữa PhoBERT và BamiBERT bị chặn
    bad_dup_core = dict(raw_report)
    bad_dup_core["module_executions"] = [
        (
            dict(rec)
            | {
                "resource_fingerprints": dict(rec["resource_fingerprints"])
                | {
                    "phobert_base_v2.core_resource_sha256": HEX_A,
                    "bamibert.core_resource_sha256": HEX_A,
                }
            }
            if rec["module_name"] == "token_analysis"
            else rec
        )
        for rec in raw_report["module_executions"]
    ]
    with pytest.raises(ValidationError):
        EdaSummaryReport.model_validate(bad_dup_core)
