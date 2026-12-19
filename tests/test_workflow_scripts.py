"""Every GitHub Actions `run:` script is valid bash.

A shell syntax error in a workflow step only shows up when that step runs,
and the Area packs workflow runs on GitHub alone, so a broken step there is
only found after minutes of building. On 2026-12-12 the "solent" job failed
this way: removing the built-in pack left an `if ... else fi` with nothing
after `else`, which bash refuses ("syntax error near unexpected token
`fi'"). This test runs `bash -n` (read the script, run nothing) over every
step of every workflow, so a mistake like that fails the quick Checks job
instead.

Run from the repo root:  python3 -m unittest discover tests
"""

import glob
import os
import re
import subprocess
import unittest

import yaml

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
WORKFLOWS = os.path.join(ROOT, ".github", "workflows")

# ${{ matrix.area }} and friends are filled in by GitHub before bash sees
# the script; a plain word stands in for them here.
EXPRESSION = re.compile(r"\$\{\{.*?\}\}", re.S)


def bash_problem(script):
    """bash's complaint about `script`, or None if it reads cleanly."""
    script = EXPRESSION.sub("X", script)
    result = subprocess.run(["bash", "-n"], input=script, text=True,
                            capture_output=True)
    return result.stderr.strip() if result.returncode else None


def bash_steps(path):
    """(job, step name, script) for each bash `run:` step in a workflow."""
    with open(path) as f:
        flow = yaml.safe_load(f)
    default = ((flow.get("defaults") or {}).get("run") or {}).get("shell")
    for job_id, job in (flow.get("jobs") or {}).items():
        job_default = ((job.get("defaults") or {}).get("run") or {}).get(
            "shell", default)
        for i, step in enumerate(job.get("steps") or []):
            if "run" not in step:
                continue
            shell = step.get("shell", job_default) or "bash"
            if not shell.split()[0].endswith("bash") and shell != "sh":
                continue  # python, pwsh, ...: not ours to check
            yield job_id, step.get("name", f"step {i + 1}"), step["run"]


class WorkflowScriptsTest(unittest.TestCase):
    def test_every_download_retries_a_refused_connection(self):
        # Plain --retry gives up at once when the server refuses the
        # connection (curl exit 7): the central-america extract failed so
        # twice on 2026-12-19 while the other regions downloaded.
        found = 0
        for path in glob.glob(os.path.join(WORKFLOWS, "*.yml")):
            for job, name, script in bash_steps(path):
                for line in script.splitlines():
                    if re.match(r"\s*curl\s", line):
                        found += 1
                        with self.subTest(job=job, step=name, line=line):
                            self.assertIn("--retry-all-errors", line)
        self.assertGreater(found, 0)

    def test_every_run_step_is_valid_bash(self):
        paths = sorted(glob.glob(os.path.join(WORKFLOWS, "*.yml")))
        self.assertTrue(paths, "no workflows found")
        steps = 0
        for path in paths:
            for job, name, script in bash_steps(path):
                steps += 1
                with self.subTest(workflow=os.path.basename(path), job=job,
                                  step=name):
                    self.assertIsNone(bash_problem(script))
        self.assertGreater(steps, 10)

    def test_catches_the_empty_else_that_broke_the_solent_job(self):
        broken = ("if grep -q '^seamarks: skipped' build.log; then\n"
                  "  echo \"::warning::${{ matrix.area }}\"\n"
                  "else\n"
                  "fi\n")
        self.assertIn("unexpected token", bash_problem(broken))
        fixed = broken.replace("else\n", "")
        self.assertIsNone(bash_problem(fixed))


if __name__ == "__main__":
    unittest.main()
