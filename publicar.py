"""Gera a versão on-line (só consulta) em dados/online, com os dados criptografados por senha.
python publicar.py            gera e deixa no computador
python publicar.py --enviar   gera e envia ao GitHub Pages (ramo gh-pages)
A senha fica em dados/senha-online.txt. Apague o arquivo para trocar a senha na próxima publicação."""
import base64
import gzip
import hashlib
import json
import os
import secrets
import subprocess
import sys

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import banco
import detalhe

SAIDA = banco.DADOS / 'online'
SENHA = banco.DADOS / 'senha-online.txt'
VOLTAS = 600_000
FORA = {'email', 'fone', 'obs'}  # contato e anotação não saem do computador

ENTRADA_HTML = '''<style>#enviar,nav a[href="#conferir"],#fm button{display:none!important}
#porta{position:fixed;inset:0;z-index:99;background:var(--rio);display:grid;place-items:center;padding:20px}#porta[hidden]{display:none}
#porta form{background:#fff;border-radius:8px;padding:28px;width:min(380px,100%);display:grid;gap:12px}#porta h1{margin:0;font-size:22px}#porta p{margin:0;color:var(--erro)}</style>
<div id="porta"><form><h1>Controle de Campanhas</h1><label for="sn">Senha de acesso</label><input id="sn" type="password" autocomplete="current-password" required autofocus><button class="principal">Entrar</button><p role="alert"></p></form></div>
'''
API = '''const PACOTES={},b64=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
async function pacote(nome,chave){
  const r=await fetch(nome+'.bin');if(!r.ok)throw Error('Não encontrado na versão on-line');
  const b=new Uint8Array(await r.arrayBuffer()),claro=await crypto.subtle.decrypt({name:'AES-GCM',iv:b.slice(0,12),additionalData:new TextEncoder().encode(nome)},chave,b.slice(12));
  return new Response(new Blob([claro]).stream().pipeThrough(new DecompressionStream('gzip'))).json()}
const CHAVE=new Promise(entrou=>{
  const f=$('#porta form'),tenta=async s=>{
    const m=await crypto.subtle.importKey('raw',new TextEncoder().encode(s),'PBKDF2',false,['deriveKey']);
    const k=await crypto.subtle.deriveKey({name:'PBKDF2',hash:'SHA-256',salt:b64('@SAL@'),iterations:@VOLTAS@},m,{name:'AES-GCM',length:256},false,['decrypt']);
    PACOTES.base=Promise.resolve(await pacote('base',k));sessionStorage.senhaCampanhas=s;$('#porta').hidden=true;entrou(k)};
  f.onsubmit=async ev=>{ev.preventDefault();const p=f.querySelector('p'),b=f.querySelector('button');p.textContent='';b.disabled=true;
    try{await tenta($('#sn').value.trim().toLowerCase())}catch(x){p.textContent=x.name=='OperationError'?'Senha incorreta.':'Não abriu: '+x.message}b.disabled=false};
  if(sessionStorage.senhaCampanhas)tenta(sessionStorage.senhaCampanhas).catch(()=>delete sessionStorage.senhaCampanhas)});
async function api(cam,corpo){
  const k=await CHAVE;
  if(corpo!==undefined)throw Error('Versão on-line é só para consulta. Altere na plataforma do computador.');
  const [rota,q]=cam.split('?');let nome='base';
  if(q!==undefined){const p=[...new URLSearchParams(q)].filter(x=>x[1]).sort((a,b)=>a[0]<b[0]?-1:1);cam='publico?'+p.map(x=>x.join('=')).join('&');const c=p.find(x=>x[0]=='campanha');if(c)nome='c'+c[1];else if(p.some(x=>x[0]=='site'))nome='sites'}
  else{const m=rota.match(/^(campanha|site)\\/(\\d+)$/);if(m)nome=m[1]=='site'?'sites':'c'+m[2]}
  const d=await(PACOTES[nome]||=pacote(nome,k).catch(x=>{delete PACOTES[nome];throw x}));
  if(!(cam in d))throw Error('Não encontrado na versão on-line');
  return structuredClone(d[cam])}
'''


def limpa(x):
    if isinstance(x, dict):
        return {k: '' if k in FORA else limpa(v) for k, v in x.items()}
    return [limpa(v) for v in x] if isinstance(x, (list, tuple)) else x


def senha():
    if not SENHA.exists():
        letras = '23456789abcdefghjkmnpqrstuvwxyz'
        SENHA.write_text('-'.join(''.join(secrets.choice(letras) for _ in range(4)) for _ in range(4)), encoding='utf-8')
    return SENHA.read_text(encoding='utf-8').strip().lower()


def pacotes(con):
    def pub(**f):
        return 'publico?' + '&'.join(f'{k}={v}' for k, v in sorted(f.items()) if v), detalhe.publico(con, **f)
    P = con.execute('SELECT DISTINCT campanha_id, site_id, agencia, substr(inicio,1,4) FROM pedido').fetchall()
    agencias, anos = {banco.chave_agencia(p[2]) for p in P}, {p[3] or '' for p in P}
    yield 'base', {'campanhas': banco.campanhas(con), 'painel': banco.painel(con), 'sites': banco.sites(con),
                   'conferir': {'pis': [], 'paginas': [], 'sugestoes': []},
                   **dict(pub(agencia=a, ano=n) for a in agencias | {''} for n in anos | {''})}
    yield 'sites', {**{f'site/{s}': banco.site(con, s) for s, in con.execute('SELECT id FROM site').fetchall()},
                    **dict(pub(site=s) for s in {p[1] for p in P if p[1]})}
    for c, in con.execute('SELECT id FROM campanha').fetchall():
        yield f'c{c}', {f'campanha/{c}': banco.campanha(con, c), **dict(pub(campanha=c, site=s) for s in {p[1] for p in P if p[0] == c} | {None})}


def troca(s, a, b):
    if s.count(a) != 1:
        raise SystemExit(f'index.html mudou; ajuste publicar.py: {a[:60]}')
    return s.replace(a, b)


def pagina(sal):
    s = (banco.RAIZ / 'index.html').read_text(encoding='utf-8')
    a, z = s.index('async function api('), s.index('// ---------- peças')
    s = s[:a] + API.replace('@SAL@', base64.b64encode(sal).decode()).replace('@VOLTAS@', str(VOLTAS)) + '\n' + s[z:]
    s = troca(s, 'const pdf=p=>`<a href="/pdf/${p.arquivo_id}#page=${p.pagina}" target="_blank" rel="noopener">${e(p.numero)}</a>`;', 'const pdf=p=>e(p.numero);')
    s = troca(s, '<meta charset="utf-8">', '<meta charset="utf-8"><meta name="robots" content="noindex,nofollow"><meta name="referrer" content="no-referrer">')
    return troca(s, '<script>\n', ENTRADA_HTML + '<script>\n')


def gerar():
    sal = os.urandom(16)
    cifra = AESGCM(hashlib.pbkdf2_hmac('sha256', senha().encode(), sal, VOLTAS))
    SAIDA.mkdir(exist_ok=True)
    for f in SAIDA.glob('*.bin'):
        f.unlink()
    with banco.abrir() as con:
        for nome, d in pacotes(con):
            iv = os.urandom(12)
            claro = gzip.compress(json.dumps(limpa(d), ensure_ascii=False).encode())
            (SAIDA / f'{nome}.bin').write_bytes(iv + cifra.encrypt(iv, claro, nome.encode()))
    (SAIDA / 'index.html').write_text(pagina(sal), encoding='utf-8', newline='\n')
    (SAIDA / '.nojekyll').write_text('')
    L = list(SAIDA.glob('*.bin'))
    print(f'{len(L)} arquivos, {sum(f.stat().st_size for f in L) / 1e6:.1f} MB em {SAIDA}')


def enviar():
    """Um único commit, sempre substituído: versão antiga não fica no histórico."""
    def git(*a, cwd=SAIDA):
        return subprocess.run(['git', *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()
    origem, nome, email = (git('config', c, cwd=banco.RAIZ) for c in ('remote.origin.url', 'user.name', 'user.email'))
    git('init', '-q', '-b', 'gh-pages')
    git('add', '-A')
    arvore = git('write-tree')
    commit = git('-c', f'user.name={nome}', '-c', f'user.email={email}', 'commit-tree', arvore, '-m', 'Versão on-line')
    git('push', '-q', '--force', origem, f'{commit}:refs/heads/gh-pages')
    print('enviado')


if __name__ == '__main__':
    gerar()
    if '--enviar' in sys.argv:
        enviar()
