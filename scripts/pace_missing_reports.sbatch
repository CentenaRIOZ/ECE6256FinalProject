#!/bin/bash
# Generate untracked reports and fresh paper assets without replacing committed files.
#SBATCH -J ladl-reports
#SBATCH --account=ece --partition=ice-cpu --qos=coe-ice
#SBATCH -N1 --ntasks-per-node=1 --cpus-per-task=8 --mem=32G
#SBATCH -t 02:00:00
#SBATCH -o logs/%x_%j.out
set -euo pipefail
cd "$SLURM_SUBMIT_DIR"
export HF_HOME=$PWD/hf_home HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
PY=$PWD/.conda-env/bin/python
"$PY" -m src.eval.tagged_runs --tag=-det1 --out results/runs_det
"$PY" -m src.eval.extended_report --runs results/runs_det --out results/extended
"$PY" -m src.eval.error_analysis --runs results/runs_det --out results/extended
"$PY" -m src.eval.dev_extraction_report --runs results/runs_det
"$PY" -m src.eval.confirm_report --runs results/runs_det --out results/confirm
"$PY" -m src.eval.replication_report --runs results/runs_det --out results/confirm
"$PY" -m src.eval.post_milestone_analysis --runs results/runs_det --out results/confirm
"$PY" -m src.eval.three_model_report --runs results/runs_det --out results/confirm
"$PY" -m src.eval.error_examples --runs results/runs_det --out results/confirm/error_examples.md
"$PY" -m src.eval.dialogue_report --runs results/runs_det --replays results/replay_followup/det_confirm --out results/followup/dialogue
"$PY" -m src.eval.followup_report --runs results/runs_det --out results/followup
"$PY" -m src.eval.scale_report --runs results/runs_det --out results/scale
"$PY" -m src.eval.failure_examples --runs results/runs_det --out results/paper_examples/failure_examples.md
"$PY" -m src.eval.paper_assets --runs results/runs_det --out results/regenerated_paper --preview results/paper_preview
echo 'All missing-result reports generated successfully.'
