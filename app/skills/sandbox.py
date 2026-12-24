# SPDX-License-Identifier: AGPL-3.0-or-later
"""Configured no-secrets sandbox adapter. Never falls back to the API host."""
import asyncio
import json
from pathlib import Path,PurePosixPath
from uuid import uuid4
from app.config import settings
from app.skills.base import Skill
from app.schemas.llm import ProviderError
from app.services.remote_tools import request_bytes


class RunCommandSkill(Skill):
    name='run_command'
    read_only=False
    memoize=False
    requires_network=True
    deferred=True
    search_keywords='shell script sandbox code python node execute compute terminal'
    description=(
        'Run a bounded command in the configured no-secrets sandbox workspace, which has outbound network but no credentials. '
        'Use it for actual computations, scripts, generated artifacts, public API reads and cloning public repositories; '
        'project engineering in a bound project uses native Forge assignments. '
        'To make a PDF, Word, PowerPoint or Excel file, call document_studio first and follow it; do not improvise '
        'one here, and never draw a document with ReportLab. '
        'It is not the live server: Orion inspects that with system_ops, and other personas ask Orion with collaborate. '
        'Each command stops after at most 120 seconds, so start long work in the background and poll its log. '
        'Returns bounded stdout/stderr, exit status and timeout information; a timeout or an unconfirmed outcome is reported '
        'as a result to inspect, never replayed automatically.')
    input_schema={'type':'object','properties':{'command':{'type':'string','minLength':1,'maxLength':16000},
        'timeout':{'type':'integer','minimum':1,'maximum':120,'default':30}},'required':['command'],'additionalProperties':False}

    async def execute(self,args,context):
        if context.task_role=='worker': return '{"status":"rejected","detail":"Read-only workers cannot execute commands."}'
        if not settings.sandbox_url: return '{"status":"unconfigured"}'
        if context.coordination: await context.coordination.ensure_active(context)
        if context.db is not None:
            from sqlalchemy import select
            from sqlalchemy.ext.asyncio import AsyncSession
            from app.models.model_policy import ToolExecutionReceipt
            async with AsyncSession(bind=context.db.bind) as reader:
                held=await reader.scalar(select(ToolExecutionReceipt.id).where(
                    ToolExecutionReceipt.user_id==context.user_id,ToolExecutionReceipt.name==self.name,
                    ToolExecutionReceipt.request_id==context.request_id,
                    ToolExecutionReceipt.status.in_(['started','unknown']),
                    ToolExecutionReceipt.call_id!=context.tool_call_id)
                    .order_by(ToolExecutionReceipt.id).limit(1))
            if held:
                return json.dumps({"status": "reconciling", "prior_receipt_id": held,
                    "detail": "A prior command is active or its outcome is unknown. This command did not start."})
        seconds=args.get('timeout',30)
        if context.effective_policy and context.effective_policy.deadline:
            import time
            seconds=min(seconds,int(context.effective_policy.deadline-time.monotonic()))
        if seconds<1: return '{"status":"deadline","detail":"No execution time remains."}'
        # The sandbox is a scratch container with no secrets and no external
        # authority, so an uncertain outcome there is an observation for the
        # model, never a reason to end the conversation (it used to be).
        unknown=('The sandbox did not confirm the outcome. The command may have partly run '
                 'or may still be running in the scratch container; inspect before repeating it.')
        # The persona's own SSH keys ride with each of its commands: the sandbox loads them into
        # an ssh-agent for this command only and never writes them to its shared disk.
        from app.services.ssh_keys import keyring
        keys=await asyncio.to_thread(keyring.private_keys,context.agent_id)
        request={'command':args['command'],'timeout':seconds,**({'ssh_keys':keys} if keys else {})}
        try:
            status,body=await request_bytes('POST',settings.sandbox_url.rstrip('/')+'/exec',
                json=request,timeout=seconds+5,maximum=220000,
                headers={'Idempotency-Key':f'{context.user_id}:{context.request_id}:{context.tool_call_id}'})
        except ProviderError as exc:
            if exc.code=='remote_not_dispatched':
                return json.dumps({'status':'unavailable','detail':'The sandbox could not be reached; the command was not sent.'})
            return json.dumps({'status':'unknown','detail':unknown})
        if status>=300: return json.dumps({'status':'rejected','http_status':status})
        try: data=json.loads(body)
        except ValueError: return json.dumps({'status':'unknown','detail':unknown})
        if not isinstance(data,dict) or type(data.get('exit_code')) is not int:
            return json.dumps({'status':'unknown','detail':unknown})
        result={'status':'finished','exit_code':data['exit_code'],'timed_out':bool(data.get('timed_out')),
            'stdout':str(data.get('stdout',''))[:12000],'stderr':str(data.get('stderr',''))[:4000],
            'output_partial':len(str(data.get('stdout','')))>12000 or len(str(data.get('stderr','')))>4000}
        if keys:
            loaded=data.get('ssh_agent')
            if isinstance(loaded,dict) and loaded.get('loaded')==len(keys):
                result['ssh_keys_loaded']=len(keys)
            else:
                result['ssh_keys_loaded']=0
                result['ssh_note']=('The sandbox did not load your SSH keys for this command'
                    +(f": {str(loaded.get('error'))[:300]}" if isinstance(loaded,dict) and loaded.get('error') else
                      '; it needs the updated sandbox image')+'. Say so instead of retrying ssh.')
        if result['timed_out']:
            stopped=bool(data.get('process_tree_stopped'))
            result['cleanup_confirmed']=stopped
            result['detail']=(f'Stopped after {seconds}s. Run long work in the background '
                '(nohup ... > log 2>&1 &) and poll the log, or narrow the command.'
                + ('' if stopped else ' Cleanup was not confirmed: the process may still be running.'))
        return json.dumps(result,ensure_ascii=False)


class DeliverFileSkill(Skill):
    name='deliver_file'
    read_only=False
    memoize=False
    requires_network=True
    deferred=True
    search_keywords='sandbox deliver file artifact download output attachment'
    description=(
        'Copy an existing sandbox workspace artifact into a native downloadable file card. '
        'Use it after a sandbox command has produced the requested file, not for arbitrary API-host paths. '
        'Only a relative workspace path is accepted and an existing output is never overwritten. '
        'Returns the registered file metadata; the chat transport displays the download card.')
    input_schema={'type':'object','properties':{'path':{'type':'string','minLength':1,'maxLength':1000},
        'title':{'type':'string','maxLength':200}},'required':['path'],'additionalProperties':False}

    async def execute(self,args,context):
        if context.task_role=='worker': return '{"status":"rejected"}'
        if not settings.sandbox_url: return '{"status":"unconfigured"}'
        raw=args['path']
        path=PurePosixPath(raw)
        if path.is_absolute() or '..' in path.parts or '\\' in raw or ':' in raw or not path.name:
            return '{"status":"rejected","detail":"Use a relative path inside the sandbox workspace."}'
        status,body=await request_bytes('GET',settings.sandbox_url.rstrip('/')+'/file',
            params={'path':str(path)},maximum=10*1024**2)
        if status>=300: return json.dumps({'status':'unavailable','http_status':status})
        name=''.join(char if char.isalnum() or char in ' ._-' else '_' for char in path.name)[:180].strip(' .') or 'artifact'
        destination=Path(settings.temp_outputs_dir)/f'{uuid4().hex}_{name}'
        def save():
            destination.parent.mkdir(parents=True,exist_ok=True)
            with destination.open('xb') as stream: stream.write(body)
        await asyncio.to_thread(save)
        from app.core.files import register_file
        return json.dumps({'status':'delivered','file':register_file(context,str(destination),args.get('title') or path.stem)})


class ReviewSandboxFileSkill(Skill):
    name='review_sandbox_file'
    read_only=True
    memoize=False
    requires_network=True
    deferred=True
    search_keywords='sandbox render preview look check pages slides document pptx docx xlsx pdf review'
    description=(
        'Render a document you built in the sandbox workspace (PPTX, DOCX, XLSX or PDF) and return its pages as '
        'pictures, so you can see it the way the owner will before delivering it. '
        'Use it after a run_command script writes a deck, report or workbook and again after every fix, until the '
        'pages are right; then hand the file over with deliver_file. '
        'Do not use it for the owner\'s own shared files (fill_document and read_chat_attachment show those) or for '
        'files on the API host. '
        'Returns the page count and up to six page images starting at first_page.')
    input_schema={'type':'object','properties':{'path':{'type':'string','minLength':1,'maxLength':1000},
        'first_page':{'type':'integer','minimum':1,'default':1},
        'pages':{'type':'integer','minimum':1,'maximum':6,'default':6}},'required':['path'],'additionalProperties':False}

    async def execute(self,args,context):
        if not settings.sandbox_url: return '{"status":"unconfigured"}'
        raw=args['path']
        path=PurePosixPath(raw)
        if path.is_absolute() or '..' in path.parts or '\\' in raw or ':' in raw or not path.name:
            return '{"status":"rejected","detail":"Use a relative path inside the sandbox workspace."}'
        suffix=path.suffix.lower()
        if suffix not in ('.pptx','.docx','.xlsx','.pdf','.odt','.doc'):
            return '{"status":"unsupported","detail":"Only PPTX, DOCX, XLSX and PDF files can be rendered."}'
        status,body=await request_bytes('GET',settings.sandbox_url.rstrip('/')+'/file',
            params={'path':str(path)},maximum=32*1024**2)
        if status>=300: return json.dumps({'status':'unavailable','http_status':status})
        from app.services.document_render import render_pages
        first=args.get('first_page',1)
        rendering=await render_pages(body,suffix,max_pages=args.get('pages',6),dpi=80,first_page=first)
        if rendering is None:
            return '{"status":"render_failed","detail":"The file could not be rendered; check it opens, then try again."}'
        if not rendering.images:
            return json.dumps({'status':'invalid_page','page_count':rendering.page_count})
        head={'status':'ok','path':str(path),'page_count':rendering.page_count,'first_page':first,
              'shown':len(rendering.images)}
        return [{'type':'text','text':json.dumps(head)},*rendering.blocks(path.name)]
