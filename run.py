"""Start the AP Invoice Agent.   python run.py   then open http://127.0.0.1:5000"""
import argparse

from app.web.server import create_app

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--reset", action="store_true", help="wipe cases, audit log and ERP changes first")
    args = ap.parse_args()
    app = create_app()
    if args.reset:
        from app import service
        service.reset()
        print("Data reset.")
    print(f"AP Invoice Agent running at http://{args.host}:{args.port}")
    app.run(host=args.host, port=args.port, debug=False, use_reloader=False, threaded=True)
