"""Migrate an existing client's endpoints, preserving account/audio/voice settings."""
import argparse
from datetime import datetime
from pathlib import Path
import shutil
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
import json
from dotenv import dotenv_values, set_key, unset_key


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def migrate(root, server):
    url = urlsplit(server)
    if url.scheme != 'https' or not url.netloc or url.username or url.password or url.query or url.fragment:
        raise ValueError('Use the trusted public HTTPS API origin')
    env = root/'.env'
    values = dotenv_values(env)
    user, key = values.get('MINDMATE_USER_ID'), values.get('MINDMATE_API_KEY')
    if not user or not key:
        raise ValueError('Existing account and API key required')
    base = server.rstrip('/')+'/users/'+quote(user,safe='')+'/inference'
    opener = build_opener(NoRedirect())
    for kind in ('tts','vlm'):
        request = Request(base+'/'+kind+'/health',headers={'X-API-Key':key,'User-Agent':'MindMateMigration/1.0'})
        with opener.open(request,timeout=15) as r:
            if json.load(r).get('status') != 'ready':
                raise RuntimeError(kind+' backend not ready; settings unchanged')
    backup = root/'backups'/('public-inference-'+datetime.now().strftime('%Y%m%d-%H%M%S'))
    backup.mkdir(parents=True,exist_ok=False)
    shutil.copy2(env,backup/'.env')
    for name,value in {'MINDMATE_SERVER_URL':server.rstrip('/'),
                       'MINDMATE_TTS_SERVER_URL':base+'/tts','MINDMATE_VLM_SERVER_URL':base+'/vlm'}.items():
        set_key(str(env),name,value)
    unset_key(str(env),'MINDMATE_VLM_TOKEN_FILE') if 'MINDMATE_VLM_TOKEN_FILE' in values else None
    env.chmod(0o600)
    (backup/'.env').chmod(0o600)
    print('Authenticated public TTS/VLM verified; client settings saved. Restart the client service.')


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1])
    parser.add_argument('--server',required=True,help='Trusted public HTTPS API origin')
    args=parser.parse_args()
    migrate(args.root.resolve(),args.server)
