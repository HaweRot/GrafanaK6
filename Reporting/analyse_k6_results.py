"""k6 legacy summary analysis engine v1.0. Standard library only."""
import argparse
import html
import json
import math
import os
import re
from pathlib import Path


def analyse(args):
    # Read legacy --summary-export data; reject missing or incompatible metrics.
    config = json.loads(args.config.read_text(encoding='utf-8'))
    metrics = json.loads(args.summary.read_text(encoding='utf-8-sig'))['metrics']
    log = args.log.read_text(encoding='utf-8-sig')
    def number(metric, field):
        value = metrics[metric][field]
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError(f'Invalid metric: {metric}.{field}')
        return value
    requests = number('http_reqs', 'count')
    iterations = number('iterations', 'count')
    rate = number('http_req_failed', 'value')
    checks = number('checks', 'value')
    if rate > 1 or checks > 1:
        raise ValueError('Rate outside 0..1')
    failed = number('http_req_failed', 'passes')
    successful = number('http_req_failed', 'fails')
    cp = number('checks', 'passes')
    cf = number('checks', 'fails')
    if failed + successful != requests or (requests and not math.isclose(failed / requests, rate, abs_tol=1e-8)):
        raise ValueError('HTTP counters disagree')
    if cp + cf and not math.isclose(cp / (cp + cf), checks, abs_tol=1e-8):
        raise ValueError('Check counters disagree')
    # Legacy threshold booleans mean breached, not passed.
    thresholds = []
    for name, metric in metrics.items():
        for expression, breached in metric.get('thresholds', {}).items():
            if type(breached) is not bool:
                raise ValueError('Unsupported threshold schema')
            thresholds.append({'metric': name, 'expression': expression, 'status': 'FAIL' if breached else 'PASS'})
    # Validate actual workload from the final console progress record.
    matches = re.findall(r'running \(([\d.]+)s\),\s*\d+/\d+ VUs,\s*(\d+) complete and (\d+) interrupted iterations', log)
    if not matches:
        raise ValueError('No execution progress records found')
    elapsed, completed, interrupted = matches[-1]
    profile = re.search(r'(\d+) looping VUs for (\S+) \(gracefulStop:', log)
    if not profile:
        raise ValueError('Unsupported workload profile')
    actual_vus, actual_duration = profile.groups()
    def seconds(value):
        parts = re.findall(r'(\d+)([hms])', value)
        if ''.join(n+u for n,u in parts) != value or not parts:
            raise ValueError(f'Unsupported duration: {value}')
        return sum(int(n)*{'h':3600,'m':60,'s':1}[u] for n,u in parts)
    p95 = number('http_req_duration', 'p(95)')
    gates = []
    def gate(name, passed):
        gates.append({'name': name, 'status': 'PASS' if passed else 'FAIL'})
    gate('HTTP failure rate', rate < config['max_http_failure_rate_exclusive'])
    gate('Functional checks', checks >= config['min_check_success_rate'] and cp+cf > 0)
    gate('Requests and iterations present', requests > 0 and iterations > 0)
    gate('Configured VUs achieved', int(actual_vus) == args.vus and number('vus','min') == args.vus and number('vus','max') == args.vus)
    gate('Configured duration achieved', seconds(actual_duration) == seconds(args.duration) and float(elapsed) >= seconds(args.duration))
    gate('Iteration completion', int(completed) == iterations and int(interrupted) == 0)
    gate('k6 exit code', args.k6_exit_code == 0)
    gate('Exported thresholds', bool(thresholds) and all(t['status']=='PASS' for t in thresholds))
    amber, red = config['p95_amber_ms'], config['p95_red_ms']
    if amber is not None and red is not None and amber >= red:
        raise ValueError('P95 amber limit must be below red limit')
    if red is not None:
        gate('P95 red limit', p95 < red)
    status = 'RED' if any(g['status']=='FAIL' for g in gates) else 'AMBER' if amber is not None and p95 >= amber else 'GREEN'
    return {'status':status, 'run_id':args.run_id, 'expected_vus':args.vus, 'duration':args.duration,
            'elapsed_seconds':float(elapsed), 'k6_exit_code':args.k6_exit_code, 'thresholds':thresholds, 'gates':gates,
            'metrics':{'requests':requests,'iterations':iterations,'interrupted':int(interrupted),'requests_per_second':number('http_reqs','rate'),
                       'http_failures':failed,'http_failure_percent':rate*100,'check_success_percent':checks*100,
                       'checks_passed':cp,'checks_failed':cf, 'iteration_avg_ms':number('iteration_duration','avg'),
                       **{label:number('http_req_duration',key) for label,key in [('min_ms','min'),('avg_ms','avg'),('median_ms','med'),('p90_ms','p(90)'),('p95_ms','p(95)'),('max_ms','max')]}},
            'notes':['Legacy summary-export schema only.','Latency SLA not assessed.' if amber is None and red is None else 'Configured P95 limits applied.','Smoke test does not establish application capacity.']}


def write_reports(report, output):
    # Render the same data to JSON, Markdown and email-ready HTML.
    output.mkdir(parents=True, exist_ok=True)
    (output/'performance-report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    rows = [('Status',report['status']),('Run ID',report['run_id'])]
    rows += [(k,v) for k,v in report.items() if k in ('expected_vus','duration','elapsed_seconds','k6_exit_code','error')]
    rows += list(report.get('metrics',{}).items())
    rows += [(g['name'],g['status']) for g in report.get('gates',[])]
    rows += [(t['metric']+' '+t['expression'],t['status']) for t in report.get('thresholds',[])]
    def fmt(v): return f'{v:.2f}' if isinstance(v,float) else str(v)
    def md(v): return fmt(v).replace('|','\\|').replace('\n',' ').replace('<','&lt;').replace('>','&gt;')
    notes = report.get('notes',[])
    markdown = '# k6 Performance Report — '+report['status']+'\n\n| Metric / gate | Result |\n|---|---|\n'+''.join(f'| {md(k)} | {md(v)} |\n' for k,v in rows)+'\n'+ '\n'.join('- '+md(n) for n in notes)+'\n'
    (output/'performance-report.md').write_text(markdown,encoding='utf-8')
    color = {'GREEN':'#167044','AMBER':'#986000','RED':'#b42318'}[report['status']]
    body = ''.join(f'<tr><td style="padding:8px;border:1px solid #ddd">{html.escape(str(k))}</td><td style="padding:8px;border:1px solid #ddd">{html.escape(fmt(v))}</td></tr>' for k,v in rows)
    document = f'<!doctype html><html><head><meta charset="utf-8"><title>k6 Performance Report</title></head><body style="font-family:Arial,sans-serif;color:#222"><h1 style="color:{color}">k6 Performance Report — {report["status"]}</h1><p>Hi Team,</p><p>Performance execution results are provided below.</p><table style="border-collapse:collapse">{body}</table>'+''.join(f'<p>{html.escape(n)}</p>' for n in notes)+'<p>Kind regards,<br>Performance Engineering</p></body></html>'
    (output/'performance-report.html').write_text(document,encoding='utf-8')
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'],'a',encoding='utf-8') as f: f.write(markdown)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('summary','log','config','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--vus',type=int,required=True)
    parser.add_argument('--duration',required=True)
    parser.add_argument('--run-id',required=True)
    parser.add_argument('--k6-exit-code',type=int,required=True)
    args = parser.parse_args()
    try:
        report = analyse(args)
    except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:
        report = {'status':'RED','run_id':args.run_id,'error':str(exc),'notes':['Analysis incomplete; do not interpret as an application threshold failure.']}
    write_reports(report,args.output)
    print('RAG:',report['status'])
    return 1 if report['status']=='RED' else 0

if __name__ == '__main__':
    raise SystemExit(main())
