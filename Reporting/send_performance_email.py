"""Send Exercise 2 reports using authenticated TLS SMTP, or preview offline."""
import argparse
import json
import os
import ssl
import smtplib
import sys
from pathlib import Path
from email.message import EmailMessage
from email import policy
from html import escape


def build_message(folder, run_id, sender, recipients, upstream_failed=False):
    # Missing reports must never be presented as a successful test.
    try:
        report = json.loads((folder / 'performance-report.json').read_text(encoding='utf-8'))
        status = report['status']
        if status not in ('GREEN', 'AMBER', 'RED') or report['run_id'] != run_id:
            raise ValueError('Invalid status or mismatched run ID')
        body = (folder / 'performance-report.html').read_text(encoding='utf-8')
        plain = (folder / 'performance-report.md').read_text(encoding='utf-8')
        if not body.strip() or not plain.strip():
            raise ValueError('Empty report')
        if upstream_failed and status != 'RED':
            raise ValueError('Upstream workflow failed despite non-RED report')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        status = 'RED'
        plain = 'Reporting or execution failure; application performance not established. ' + str(exc)
        body = '<html><body><h1>RED — Pipeline failure</h1><p>' + escape(plain) + '</p></body></html>'
    # Include a link to the exact workflow run when executing in GitHub.
    repo = os.getenv('GITHUB_REPOSITORY', '')
    github_id = os.getenv('GITHUB_RUN_ID', '')
    url = f"{os.getenv('GITHUB_SERVER_URL', 'https://github.com')}/{repo}/actions/runs/{github_id}" if repo and github_id else ''
    if url:
        plain += '\nWorkflow: ' + url
        link = f'<p><a href="{escape(url, quote=True)}">View GitHub workflow run</a></p>'
        body = body.replace('</body>', link + '</body>') if '</body>' in body else body + link
    msg = EmailMessage(policy=policy.SMTP)
    msg['Subject'] = f'{status} | QuickPizza Performance Test | Run {run_id}'
    msg['From'] = sender
    msg['To'] = ', '.join(recipients)
    msg.set_content(plain)
    msg.add_alternative(body, subtype='html')
    # Attach only standardized reports, not potentially sensitive raw logs.
    for name, main, sub in [('performance-report.json','application','json'), ('performance-report.md','text','markdown')]:
        path = folder / name
        if path.is_file():
            msg.add_attachment(path.read_bytes(), maintype=main, subtype=sub, filename=name)
    return msg, status


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--results', type=Path, required=True)
    p.add_argument('--run-id', required=True)
    p.add_argument('--preview', type=Path)
    p.add_argument('--upstream-failed', action='store_true')
    args = p.parse_args()
    try:
        # Preview requires no credentials and never connects to SMTP.
        sender = os.getenv('SMTP_FROM') or ('sender@example.invalid' if args.preview else '')
        recipients = [x.strip() for x in os.getenv('SMTP_TO', 'recipient@example.invalid' if args.preview else '').split(',') if x.strip()]
        if not sender or not recipients:
            raise ValueError('SMTP_FROM and SMTP_TO are required')
        msg, status = build_message(args.results, args.run_id, sender, recipients, args.upstream_failed)
        if args.preview:
            args.preview.parent.mkdir(parents=True, exist_ok=True)
            args.preview.write_bytes(msg.as_bytes())
            print(f'Preview generated: {status}; no email sent')
            return 0
        host = os.environ['SMTP_HOST']
        port = int(os.environ['SMTP_PORT'])
        mode = os.getenv('SMTP_SECURITY', 'starttls').lower()
        user, password = os.environ['SMTP_USERNAME'], os.environ['SMTP_PASSWORD']
        if not all((host, user, password)) or mode not in ('starttls','ssl'):
            raise ValueError('Invalid SMTP configuration')
        context = ssl.create_default_context()
        client = smtplib.SMTP_SSL(host, port, timeout=30, context=context) if mode == 'ssl' else smtplib.SMTP(host, port, timeout=30)
        with client as smtp:
            if mode == 'starttls':
                smtp.ehlo()
                smtp.starttls(context=context)
                smtp.ehlo()
            smtp.login(user, password)
            refused = smtp.send_message(msg, from_addr=sender, to_addrs=recipients)
            if refused:
                raise RuntimeError('One or more recipients refused; partial delivery possible')
        print(f'SMTP accepted {status} notification for {len(recipients)} recipient(s)')
        return 0
    except Exception as exc:
        # Do not print server responses, credentials or recipient addresses.
        print(f'Email reporting failed: {type(exc).__name__}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
