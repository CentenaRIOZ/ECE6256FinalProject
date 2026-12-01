"""Submit the missing-result pipeline with explicit Slurm dependencies.

Run from the repository root. Requires PACE Slurm access. Records every submitted
job immediately in results/submissions/ so partial submissions remain inspectable.
"""
import argparse
import datetime
import json
import os
from pathlib import Path
import subprocess


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--setup-after', help='existing setup job to wait for before retrying corrected setup')
    args = ap.parse_args()
    Path('logs').mkdir(exist_ok=True)
    out = Path('results/submissions')
    out.mkdir(parents=True, exist_ok=True)
    manifest = out / (datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '.json')
    jobs = []
    env = os.environ.copy()
    env.pop('RUN_TAG', None)
    env.pop('CACHE_SUFFIX', None)
    env.pop('LIMIT', None)
    env.pop('LOCAL_WEIGHTS', None)
    env['HF_TOKEN_PATH'] = str(Path.home() / 'scratch/hf_cache/token')

    def submit(label, arguments, dependencies=(), extra=None, after='afterok'):
        command = ['sbatch', '--parsable', '--kill-on-invalid-dep=yes']
        if dependencies:
            command += ['--dependency=' + after + ':' + ':'.join(dependencies)]
        command += arguments
        job_env = {**env, **(extra or {})}
        result = subprocess.run(command, env=job_env, check=True, capture_output=True, text=True)
        job = result.stdout.strip().split(';')[0]
        if not job.isdigit():
            raise RuntimeError(result.stdout + result.stderr)
        jobs.append(dict(label=label, job_id=job, dependencies=list(dependencies), command=command,
                         environment=extra or {}))
        manifest.write_text(json.dumps(jobs, indent=2) + '\n')
        print(label + ': ' + job, flush=True)
        return job

    setup = submit('setup', ['scripts/pace_setup.sbatch'],
                   [args.setup_after] if args.setup_after else [], after='afterany')
    download = submit('download-mistral', ['scripts/pace_download.sbatch', 'mistralai/Mistral-7B-Instruct-v0.3'], [setup])
    tokenizers = submit('download-large-tokenizers', ['scripts/pace_download.sbatch',
        'Qwen/Qwen2.5-14B-Instruct', 'Qwen/Qwen2.5-32B-Instruct',
        'mistralai/Mistral-Small-24B-Instruct-2501'], [setup], {'TOKENIZER_ONLY': '1'})
    tests = submit('unit-tests', ['--job-name=ladl-tests', '--account=ece', '--partition=ice-cpu',
        '--qos=coe-ice', '--cpus-per-task=4', '--mem=16G', '--time=00:20:00',
        '--output=logs/%x_%j.out', '--wrap=.conda-env/bin/python -m pytest -q tests'], [download, tokenizers])
    base = []
    for model in ('qwen7b', 'llama8b', 'mistral7b'):
        modes = ('hardcap,extended,confirm,replicate,v2-robust' if model == 'mistral7b'
                 else 'full,extended,dev,confirm,replicate,v2-robust')
        base.append(submit(model + '-main', ['-t', '03:00:00', 'scripts/pace_experiment.sbatch',
            'configs/' + model + '.yaml', 'confirm-smoke,' + modes], [tests],
            {'RUN_TAG': '-det1', 'CACHE_SUFFIX': 'det1', 'SKIP_EXISTING': '1'}))
    finished = []
    for model, run in (('qwen7b', 'qwen2.5-7b'), ('llama8b', 'llama3.1-8b'), ('mistral7b', 'mistral-7b-v0.3')):
        finished.append(submit(model + '-followup-retrieval-forgery', ['-t', '03:00:00',
            'scripts/pace_experiment.sbatch', 'configs/' + model + '.yaml', 'noise,swap,newconds'], base,
            {'CACHE_SUFFIX': 'followup', 'SKIP_EXISTING': '1'}))
        finished.append(submit(model + '-latency', ['scripts/pace_experiment.sbatch',
            'configs/' + model + '.yaml', 'latency'], base,
            {'CACHE_SUFFIX': 'latency', 'LIMIT': '8', 'SKIP_EXISTING': '1'}))
        finished.append(submit(model + '-confirm-replay', ['scripts/pace_replay.sbatch',
            run + '-det1-pace-confirm', 'cache/llm_' + model + '_det1.sqlite'], base,
            {'REPLAY_OUT': 'results/replay_followup/det_confirm/' + run}))
    for model in ('qwen14b', 'qwen32b', 'mistral24b'):
        finished.append(submit(model + '-scale', ['-t', '03:00:00', 'scripts/pace_experiment.sbatch',
            'configs/' + model + '.yaml', 'scale'], [tests],
            {'LOCAL_WEIGHTS': '1', 'CACHE_SUFFIX': 'scale', 'SKIP_EXISTING': '1'}))
    submit('reports', ['scripts/pace_missing_reports.sbatch'], finished)
    print('Manifest: ' + str(manifest))


if __name__ == '__main__':
    main()
