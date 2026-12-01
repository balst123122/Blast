"""Bot-Hosting.net entry point: run a single website + controller process."""
import os, threading, logging
from dotenv import load_dotenv
load_dotenv()
from app import app
from worker import run_forever
from waitress import serve
if __name__=='__main__':
    logging.basicConfig(level=logging.INFO)
    threading.Thread(target=run_forever,name='provider-controller',daemon=True).start()
    serve(app,host='0.0.0.0',port=int(os.getenv('SERVER_PORT',os.getenv('PORT','8080'))),threads=4,max_request_body_size=12*1024*1024)
