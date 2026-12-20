"""生成两个服务专用开发配置，不读取旧工程凭据，不覆盖已有配置。"""
from pathlib import Path
import json
import secrets

ROOT=Path(__file__).resolve().parents[1]


def main():
    java=ROOT/'commerce/.env'
    agent=ROOT/'agent/.env'
    if java.exists() or agent.exists():
        raise SystemExit('Existing .env preserved. Configure the two services manually or use a clean checkout.')
    values={name:secrets.token_hex(32) for name in ('GLOBEX_DB_PASSWORD','GLOBEX_ROOT_PASSWORD','GLOBEX_ADMIN_TOKEN','GLOBEX_ALICE_TOKEN','GLOBEX_BOB_TOKEN')}
    values.update(GLOBEX_EVENT_TRANSPORT='local',GLOBEX_DEMO_PAYMENTS_ENABLED='true',GLOBEX_JAVA_PORT='18083',
        GLOBEX_DATABASE_URL='jdbc:mysql://127.0.0.1:13326/globex?useUnicode=true&characterEncoding=utf8&serverTimezone=UTC',GLOBEX_REDIS_PORT='16491')
    java.write_text('\n'.join(k+'='+v for k,v in values.items())+'\n',encoding='utf-8')
    env={'TRADE_BACKEND':'java','JAVA_COMMERCE_URL':'http://127.0.0.1:18083',
        'JAVA_COMMERCE_BUYER_TOKENS':json.dumps({'alice':values['GLOBEX_ALICE_TOKEN'],'bob':values['GLOBEX_BOB_TOKEN']}),
        'IDENTITY_MODE':'hmac','IDENTITY_HMAC_SECRET':secrets.token_hex(32),'SESSION_OWNER_BINDING':'1',
        'PORT':'18084','QUEUE_ENABLED':'0','AUTOMATION_WORKER_MODE':'off','SEMANTIC_CACHE_ENABLED':'0',
        'LLM_API_KEY':'','LLM_BASE_URL':'','LLM_MODEL':'','EMBEDDING_API_KEY':'','EMBEDDING_BASE_URL':'',
        'DATA_DIR':str(ROOT/'agent/.local/runtime').replace('\\','/')}
    agent.write_text('\n'.join(k+'='+v for k,v in env.items())+'\n',encoding='utf-8')
    print('Created commerce/.env and agent/.env with independent random local credentials; no values printed.')


if __name__=='__main__':main()
