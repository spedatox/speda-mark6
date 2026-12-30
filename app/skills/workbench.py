"""repo_work: Optimus codes, checks and commits in his office folders himself."""
import json

from app.skills.base import Skill


class RepoWorkSkill(Skill):
    name = 'repo_work'
    read_only = False
    memoize = False
    requires_network = True
    restricted_to = frozenset({'optimus'})
    search_keywords = 'edit file write code run test build diff commit push repository folder office hands'
    description = (
        "Your own hands in a coding job's folder: 'read' a file or folder, 'edit' an exact piece of a file, 'write' a whole "
        "file, 'run' a shell command, 'diff' everything that is not published yet, and 'commit' it. "
        "A build or test suite that may take minutes runs with background true: it gets up to an hour, its result comes to this "
        "chat by itself, 'output' shows it so far and 'stop' ends it. "
        'Use it to do small jobs yourself (open one with coding_job start, by self) and to check and finish what an Autobot '
        'left. Commands run in a fresh container on the folder, as an ordinary user with internet and no credentials: files, '
        'virtualenvs and node_modules stay, background processes and system packages do not, so start and test a server in one '
        'command. Search with rg and run the project\'s own tests, type checks and builds there. git status and git diff there compare '
        'with the job\'s last published commit; local commits, branches and resets of its history do not last. '
        "'commit' records the change with your message and pushes it: to the job's branch and its pull request on the owner's "
        'repositories, to the default branch on your own. It refuses a version whose diff you have not been shown, and one that undoes work the job already published unless undo_published is true. '
        'It never force-pushes. It does not reach the live server (Orion does) or folders an Autobot is working in.')
    input_schema = {'type': 'object', 'properties': {
        'action': {'type': 'string', 'enum': ['read', 'edit', 'write', 'run', 'output', 'stop', 'diff', 'commit']},
        'job_id': {'type': 'string', 'pattern': '^[a-f0-9]{32}$'},
        'path': {'type': 'string', 'maxLength': 500, 'description': 'read, edit, write: relative to the repository folder; empty reads the top folder.'},
        'offset': {'type': 'integer', 'minimum': 1, 'description': 'read: first line.'},
        'limit': {'type': 'integer', 'minimum': 1, 'maximum': 5000, 'description': 'read: number of lines.'},
        'old_text': {'type': 'string', 'minLength': 1, 'maxLength': 60000, 'description': 'edit: the exact current text, unique in the file.'},
        'new_text': {'type': 'string', 'maxLength': 60000, 'description': 'edit: what replaces it; empty deletes it.'},
        'replace_all': {'type': 'boolean', 'description': 'edit: replace every occurrence.'},
        'content': {'type': 'string', 'maxLength': 400000, 'description': 'write: the whole file.'},
        'command': {'type': 'string', 'minLength': 1, 'maxLength': 16000, 'description': 'run: a POSIX shell command.'},
        'timeout': {'type': 'integer', 'minimum': 1, 'maximum': 7200, 'description': 'run: seconds. Omitted: 120, or the full limit in the background. At most 600 unless in the background.'},
        'background': {'type': 'boolean', 'description': 'run: true for a long build or test suite; the turn does not wait for it.'},
        'paths': {'type': 'array', 'items': {'type': 'string', 'minLength': 1, 'maxLength': 500}, 'maxItems': 50,
                  'description': 'diff: only these files or folders. Omitted, a large diff continues with what you have not seen.'},
        'message': {'type': 'string', 'minLength': 8, 'maxLength': 8000,
                    'description': 'commit: a short subject line, a blank line, then what changed and why.'},
        'undo_published': {'type': 'boolean', 'description': 'commit: true only when undoing work this job already published is the point.'},
    }, 'required': ['action', 'job_id'], 'additionalProperties': False}

    def available(self, context):
        coding = getattr(context.coordination, 'coding', None)
        return bool(context.run_id and coding and getattr(coding, 'bench', None) and context.coordination.projects.enabled
                    and context.task_role != 'worker')

    async def extend_turn(self, args, context):
        if self.available(context):
            from app.services.workbench import extend_turn
            await extend_turn(context, context.coordination.coding.settings)

    async def execute(self, args, context):
        from app.services.coordination_budget import CoordinationError
        from app.services.github_access import GitHubAccessError
        if not self.available(context):
            return json.dumps({'status': 'unavailable', 'detail': 'Repository work needs project execution and a live chat run.'})
        action, job, bench = args['action'], args['job_id'], context.coordination.coding.bench
        needs = {'edit': ('path', 'old_text', 'new_text'), 'write': ('path', 'content'), 'run': ('command',),
                 'commit': ('message',)}.get(action, ())
        missing = [k for k in needs if args.get(k) is None]
        if missing:
            return json.dumps({'status': 'error', 'code': 'arguments', 'detail': f"{action} needs {', '.join(missing)}."})
        await context.coordination.ensure_active(context)
        try:
            if action == 'read':
                result = await bench.read(context, job, args.get('path', ''), args.get('offset', 1), args.get('limit', 1500))
            elif action == 'edit':
                result = await bench.edit(context, job, args['path'], args['old_text'], args['new_text'], args.get('replace_all', False))
            elif action == 'write':
                result = await bench.write(context, job, args['path'], args['content'])
            elif action == 'run' and args.get('background'):
                result = await bench.start_command(context, job, args['command'], args.get('timeout'))
            elif action == 'output':
                result = await bench.output(context, job)
            elif action == 'stop':
                result = await bench.stop(context, job)
            elif action == 'run':
                result = await bench.run(context, job, args['command'], args.get('timeout', 120))
            elif action == 'diff':
                result = await bench.diff(context, job, args.get('paths') or ())
            else:
                result = await bench.commit(context, job, args['message'], args.get('undo_published', False))
            return json.dumps({'status': 'ok', **result}, ensure_ascii=False)
        except (CoordinationError, GitHubAccessError) as exc:
            return json.dumps({'status': 'error', 'code': exc.code, 'detail': str(getattr(exc, 'detail', None) or exc)}, ensure_ascii=False)
        except OSError as exc:
            return json.dumps({'status': 'error', 'code': 'file', 'detail': exc.strerror or type(exc).__name__})
