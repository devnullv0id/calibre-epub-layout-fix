#!/usr/bin/env python3
"""The job status must follow the actual stage, not sit on "Starting".

    calibre-debug tests/test_progress.py
"""

import os
import shutil
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
FAILURES = []


def check(name, cond, msg):
    print(('  PASS  ' if cond else '  FAIL  ') + '%-14s %s' % (name, msg))
    if not cond:
        FAILURES.append('%s: %s' % (name, msg))


class FakeQueue(object):
    """Stands in for the notifications queue a ThreadedJob hands to its worker."""

    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)


def main():
    from calibre.customize.ui import initialize_plugins
    initialize_plugins()
    from calibre_plugins.epub_layout_fix import jobs
    from calibre_plugins.epub_layout_fix.config import current_settings

    subprocess.run([sys.executable, os.path.join(HERE, 'make_fixtures.py')],
                   check=True, capture_output=True, cwd=HERE)
    tmp = tempfile.mkdtemp(prefix='eplfprog')
    try:
        book = os.path.join(tmp, 'b.epub')
        shutil.copy(os.path.join(HERE, 'fixtures', 'epub2.epub'), book)
        shutil.rmtree(os.path.join(HERE, 'fixtures'), ignore_errors=True)

        q = FakeQueue()
        res = jobs.run_single({'path': book, 'title': 'Test Book',
                               'settings': current_settings(),
                               'polish_ops': {'upgrade_book': True},
                               'target_version': '3', 'beautify': True, 'check_book': True},
                              notifications=q)

        check('run', not res['error'], 'completed: %s' % (res['error'] or 'ok'))

        msgs = [m for _f, m in q.items]
        fracs = [f for f, _m in q.items]
        print('        stages reported: %s' % msgs)

        check('progress', len(q.items) >= 4,
              '%d progress updates (not just "Starting")' % len(q.items))
        for want in ('Polishing', 'Upgrading to EPUB 3', 'Repairing images and cover',
                     'Correcting what Check book finds', 'Beautifying all files', 'Done'):
            check('progress', any(want in m for m in msgs), 'reports %r' % want)
        check('progress', fracs == sorted(fracs), 'fractions increase monotonically: %s' % fracs)
        check('progress', fracs[-1] == 1.0, 'ends at 100%% (got %s)' % fracs[-1])

        # a conversion job should additionally report the convert stage
        q2 = FakeQueue()
        src = os.path.join(tmp, 'src.epub')
        shutil.copy(book, src)
        out = os.path.join(tmp, 'out.epub')
        res2 = jobs.run_single({'path': out, 'title': 'Converted', 'convert_from': src,
                                'settings': current_settings(), 'polish_ops': None,
                                'target_version': '3'}, notifications=q2)
        msgs2 = [m for _f, m in q2.items]
        check('convert', not res2['error'], 'conversion job ok: %s' % (res2['error'] or 'yes'))
        check('convert', any('Converting' in m for m in msgs2),
              'reports the conversion stage: %s' % msgs2)

        # A dry run must not look like a real one in the job list. calibre shows the last
        # progress message as the job's Status, so every stage has to say so.
        q3 = FakeQueue()
        book3 = os.path.join(tmp, 'dry.epub')
        shutil.copy(book, book3)
        jobs.run_single({'path': book3, 'title': 'Dry', 'settings': current_settings(),
                         'polish_ops': {'upgrade_book': True}, 'target_version': '3',
                         'dry_run': True}, notifications=q3)
        msgs3 = [m for _f, m in q3.items]
        check('dry', all(m.startswith('Dry run:') for m in msgs3),
              'every status says it is a dry run: %s' % msgs3)
        check('dry', 'nothing saved' in msgs3[-1],
              'and the last one says nothing was kept: %r' % msgs3[-1])
        check('dry', not any(m == 'Done' for m in msgs3),
              'never the same "Done" a real run ends on')

        # Cancelling a running job only sets a flag. Whether the work stops is up to the worker.
        def cancelled_while(stage, job):
            abort = threading.Event()

            class CancellingQueue(FakeQueue):
                def put(self, item):
                    FakeQueue.put(self, item)
                    if stage in item[1]:
                        abort.set()

            queue = CancellingQueue()
            result = jobs.run_single(dict(job, settings=current_settings(), target_version='3'),
                                     notifications=queue, abort=abort)
            return result, [m for _f, m in queue.items]

        book4 = os.path.join(tmp, 'cancelled.epub')
        shutil.copy(src, book4)
        res4, msgs4 = cancelled_while('Polishing', {'path': book4,
                                                    'polish_ops': {'upgrade_book': True}})
        check('cancel', res4['error'] == 'cancelled' and msgs4[-1] == 'Polishing',
              'no stage starts after the one it was cancelled in: %s, %s' % (res4['error'], msgs4))
        out4 = os.path.join(tmp, 'cancelled-out.epub')
        res4, msgs4 = cancelled_while('Converting', {'path': out4, 'convert_from': src})
        check('cancel', res4['error'] == 'cancelled' and not os.path.exists(out4),
              'a conversion is not even finished: %s, %s' % (res4['error'], msgs4))

        # --- a conversion has a process of its own, like calibre's ------------------------
        from calibre.ptempfile import base_dir
        from calibre.utils.ipc import simple_worker
        from calibre.utils.logging import Log

        class Listener(object):
            """Takes what is logged, and cancels with the first of it if told to."""

            def __init__(self, abort=None):
                self.heard, self.abort = [], abort

            def prints(self, level, *args, **kw):
                self.heard.append(' '.join(map(str, args)))
                if self.abort is not None:
                    self.abort.set()

        def convert(source, abort=None):
            log = Log()
            log.outputs = [Listener(abort)]
            before = set(os.listdir(base_dir()))
            try:
                outcome = jobs.convert_to_epub(source, out5, log=log, abort=abort)
            except jobs.Cancelled:
                outcome = 'cancelled'
            left = sorted(set(os.listdir(base_dir())) - before)
            return outcome, '\n'.join(log.outputs[0].heard), left

        out5 = os.path.join(tmp, 'own-process.epub')
        outcome, heard, left = convert(src)
        check('process', outcome == (True, '') and 'Creating EPUB Output' in heard,
              'its output ends up in the log of the job: %d lines' % len(heard.splitlines()))
        check('process', not left, 'nothing it unpacked stays behind: %s' % left)
        os.remove(out5)

        long_text = os.path.join(tmp, 'long.txt')
        with open(long_text, 'w', encoding='utf-8') as f:
            f.write('Just one of many paragraphs.\n\n' * 40000)
        outcome, heard, left = convert(long_text, threading.Event())
        check('process', outcome == 'cancelled' and heard and not os.path.exists(out5),
              'it stops halfway if it is cancelled: %s' % (outcome,))
        check('process', not left, 'and leaves nothing behind either: %s' % left)

        start = simple_worker.two_part_fork_job

        def doomed(*args):
            run = start(*args)
            run.worker.child.kill()
            return run

        simple_worker.two_part_fork_job = doomed
        try:
            outcome, heard, left = convert(src)
        finally:
            simple_worker.two_part_fork_job = start
        check('process', outcome[0] is False and outcome[1],
              'one that dies is a conversion that failed: %s' % (outcome,))
        check('process', not left, 'which leaves nothing behind: %s' % left)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print('\n%d failure(s)' % len(FAILURES))
    for f in FAILURES:
        print('   !!', f)
    return 1 if FAILURES else 0


if __name__ == '__main__':
    sys.exit(main())
