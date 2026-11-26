import base64
import http.server
import json
import os
import socketserver
import sys
import threading
import urllib.parse
import webbrowser
from concurrent.futures import ThreadPoolExecutor

from fotmob_engine import analyze_fixture, search_suggest
from html_exporter import generate_standalone_html_report
from ocr_helper import ocr_image_bytes
from prediction_ledger import export_ledger_csv, settle_and_generate_report

PORT = int(os.environ.get("PORT", 8000))
DIRECTORY = os.path.dirname(os.path.abspath(__file__))


class ThreadingHTTPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


class FootballAnalysisHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=DIRECTORY, **kwargs)

    def _send_json(self, status, data):
        payload = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-type', 'application/json; charset=utf-8')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path in ('/', '/index.html'):
            self.send_response(200)
            self.send_header('Content-type', 'text/html; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            with open(os.path.join(DIRECTORY, 'index.html'), 'rb') as f:
                self.wfile.write(f.read())
            return

        if path == '/healthz':
            self._send_json(200, {'status': 'ok', 'service': 'pword-football-mobile'})
            return

        if path == '/manifest.webmanifest':
            self.send_response(200)
            self.send_header('Content-type', 'application/manifest+json; charset=utf-8')
            self.send_header('Cache-Control', 'public, max-age=3600')
            self.end_headers()
            with open(os.path.join(DIRECTORY, 'manifest.webmanifest'), 'rb') as f:
                self.wfile.write(f.read())
            return

        if path == '/sw.js':
            self.send_response(200)
            self.send_header('Content-type', 'application/javascript; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            with open(os.path.join(DIRECTORY, 'sw.js'), 'rb') as f:
                self.wfile.write(f.read())
            return

        if path == '/api/sample-reference':
            ref_path = os.path.join(DIRECTORY, 'all_analyses_output.json')
            if os.path.exists(ref_path):
                with open(ref_path, 'rb') as f:
                    data = f.read()
                self.send_response(200)
                self.send_header('Content-type', 'application/json; charset=utf-8')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(data)
                return
            self._send_json(404, {'error': 'Sample reference not found'})
            return

        if path == '/api/search':
            term = query.get('term', [''])[0]
            self._send_json(200, search_suggest(term))
            return

        if path == '/api/post-match-report':
            try:
                report = settle_and_generate_report(fetch_live=True)
                self._send_json(200, report)
            except Exception as e:
                self._send_json(500, {'error': str(e)})
            return

        if path == '/api/calibration-dashboard':
            try:
                refresh = query.get('refresh', ['0'])[0] == '1'
                report = settle_and_generate_report(fetch_live=refresh)
                self._send_json(200, report)
            except Exception as e:
                self._send_json(500, {'error': str(e)})
            return

        if path == '/api/export-ledger-csv':
            try:
                csv_data = export_ledger_csv()
                self.send_response(200)
                self.send_header('Content-type', 'text/csv; charset=utf-8')
                self.send_header('Content-Disposition', 'attachment; filename="pword_predictions_ledger.csv"')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(csv_data.encode('utf-8'))
            except Exception as e:
                self._send_json(500, {'error': str(e)})
            return

        return super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        content_length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(content_length).decode('utf-8')

        if path == '/api/ocr-image':
            try:
                payload = json.loads(body)
                b64 = payload.get('image_base64', '')
                if ',' in b64:
                    b64 = b64.split(',', 1)[1]
                image_bytes = base64.b64decode(b64)
                res = ocr_image_bytes(image_bytes, resolve_with_fotmob=True)
                self._send_json(200, res)
            except Exception as e:
                self._send_json(500, {'error': str(e), 'fixtures': []})
            return

        if path == '/api/analyze-batch':
            try:
                payload = json.loads(body)
                fixtures = payload.get('fixtures', [])

                def _worker(f):
                    home = f.get('home', '').strip()
                    away = f.get('away', '').strip()
                    time_str = f.get('time', '').strip()
                    if not home or not away:
                        return None
                    try:
                        return analyze_fixture(home, away, time_str)
                    except Exception as exc:
                        return {
                            'home': home,
                            'away': away,
                            'time': time_str or '03.00',
                            'tournament': 'Matchday',
                            'metadata': {'model_version': 'fallback', 'sources': []},
                            'analysis': {
                                'rekomendasi_utama': f'Data sementara belum lengkap ({home} vs {away})',
                                'handicap_pick': '-',
                                'analisis_gol': 'Perlu verifikasi ulang',
                                'prediksi_skor': '-',
                                'btts': '-',
                                'confidence': 50,
                                'narasi': f'Gagal mengambil sebagian data FotMob: {exc}',
                                'model_probs': {'prob_home': 34, 'prob_draw': 32, 'prob_away': 34, 'prob_over25': 50, 'prob_under25': 50, 'xg_home': 1.2, 'xg_away': 1.1},
                                'validation': {'consistency_passed': False, 'passed_count': 0, 'total_checks': 8, 'warnings': [str(exc)], 'checks': []}
                            }
                        }

                with ThreadPoolExecutor(max_workers=3) as executor:
                    results = list(filter(None, executor.map(_worker, fixtures)))

                self._send_json(200, results)
            except Exception as e:
                self._send_json(500, {'error': str(e)})
            return

        if path == '/api/export-html':
            try:
                payload = json.loads(body)
                results = payload.get('results', [])
                title = payload.get('title', 'PWORD Matchday Intel — Gen Z Report')
                html_doc = generate_standalone_html_report(results, title=title)
                self.send_response(200)
                self.send_header('Content-type', 'text/html; charset=utf-8')
                self.send_header('Access-Control-Allow-Origin', '*')
                self.end_headers()
                self.wfile.write(html_doc.encode('utf-8'))
            except Exception as e:
                self._send_json(500, {'error': str(e)})
            return

        if path == '/api/post-match-report':
            try:
                payload = json.loads(body) if body else {}
                match_ids = payload.get('match_ids')
                report = settle_and_generate_report(match_ids=match_ids)
                self._send_json(200, report)
            except Exception as e:
                self._send_json(500, {'error': str(e)})
            return

        if path == '/api/analyze-single':
            try:
                payload = json.loads(body)
                home = payload.get('home', '').strip()
                away = payload.get('away', '').strip()
                time_str = payload.get('time', '').strip()
                res = analyze_fixture(home, away, time_str)
                self._send_json(200, res)
            except Exception as e:
                self._send_json(500, {'error': str(e)})
            return

        self.send_response(404)
        self.end_headers()

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()


def run_server(port=PORT, open_browser=False):
    actual_port = port
    httpd = None
    for candidate in range(port, port + 10):
        try:
            httpd = ThreadingHTTPServer(("", candidate), FootballAnalysisHandler)
            actual_port = candidate
            break
        except OSError:
            continue
    if httpd is None:
        raise RuntimeError(f"Tidak bisa membuka port {port}-{port+9}")

    with httpd:
        url = f"http://localhost:{actual_port}"
        print("=" * 60)
        print(" PWORD Football AI & FotMob Intelligence Server Running!")
        print(f" URL: {url}")
        print(" Press Ctrl+C to stop.")
        print("=" * 60)
        if open_browser:
            threading.Timer(0.7, lambda: webbrowser.open(url)).start()
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down server.")


if __name__ == '__main__':
    args = sys.argv[1:]
    open_b = '--open' in args
    port_args = [a for a in args if a.isdigit()]
    port = int(port_args[0]) if port_args else PORT
    run_server(port, open_browser=open_b)
