"""Run `claude -p` and parse the JSON object in its reply. A malformed reply is sent back to the same session to be
corrected, which costs far less than asking again from scratch."""
import json, subprocess, time

FIX = ('Your reply was not valid JSON ({err}). Reply again with the same content as one valid JSON object, '
       'escaping quotes and newlines inside strings, and nothing else.')

def ask(prompt, cwd, tools=False, timeout=900, fixes=2):
    base = ['claude', '-p', '--model', 'sonnet', '--output-format', 'json']
    if tools:
        base += ['--allowedTools', 'Read,Grep,Glob']
    cmd, text_in, cost = base, prompt, 0.0
    for attempt in range(fixes + 1):
        try:
            r = subprocess.run(cmd, input=text_in, capture_output=True, text=True, cwd=cwd, timeout=timeout)
        except FileNotFoundError:  # the claude CLI can vanish for a few seconds while it auto-updates
            time.sleep(20)
            try:
                r = subprocess.run(cmd, input=text_in, capture_output=True, text=True, cwd=cwd, timeout=timeout)
            except FileNotFoundError:
                raise SystemExit('The claude CLI was not found. Install Claude Code and log in, then run again.')
        if r.returncode or not r.stdout.strip():
            raise RuntimeError(f'claude -p failed (exit {r.returncode}): {(r.stderr or r.stdout)[-800:]}')
        env = json.loads(r.stdout)
        cost += env.get('total_cost_usd') or 0
        reply = env.get('result') or ''
        try:
            body = json.loads(reply[reply.index('{'):reply.rindex('}') + 1])
            body['_cost'] = cost
            return body
        except ValueError as e:
            err = e
            cmd, text_in = base + ['--resume', env['session_id']], FIX.format(err=e)
    raise RuntimeError(f'claude -p returned invalid JSON {fixes + 1} times; last error: {err}')
