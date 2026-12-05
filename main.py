import asyncio, logging, os, sqlite3
from pathlib import Path
import sys, traceback

def diagnostic(message):
    print(message, file=sys.stderr, flush=True)
    try:
        path=Path(os.getenv('DATA_DIR','data')); path.mkdir(parents=True,exist_ok=True)
        with (path/'startup.log').open('a',encoding='utf-8') as f:
            f.write(message+'\n')
    except OSError as exc:
        print('Cannot write startup.log: '+type(exc).__name__,file=sys.stderr,flush=True)

def safe_error(exc):
    msg=''.join(traceback.format_exception(type(exc),exc,exc.__traceback__))
    token=os.getenv('BOT_TOKEN')
    return msg.replace(token,'[REDACTED]') if token else msg


class Engine:
    def __init__(self):
        self.chat=int(os.environ['GROUP_ID']); self.admin=int(os.environ['ADMIN_ID'])
        path=Path(os.getenv('DATA_DIR','data')); path.mkdir(parents=True,exist_ok=True)
        self.db=sqlite3.connect(path/'match_centre.sqlite3'); self.db.execute('PRAGMA journal_mode=WAL')
        self.run('CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
        self.live=LiveMatch(self)
    def run(self,sql,args=()):
        cur=self.db.execute(sql,args); self.db.commit(); return cur
    def allowed(self,u): return u.effective_user and u.effective_user.id==self.admin and u.effective_chat.type=='private'
    async def start(self,app):
        diagnostic("Telegram initialized; starting match loop")
        self.task=asyncio.create_task(self.live.loop(app.bot))
        self.sender=asyncio.create_task(self.live.delivery.sender(app.bot))
    async def stop(self,app):
        tasks=([self.task,self.sender] if hasattr(self,"task") else [])+([self.live.job] if self.live.job else [])
        for t in tasks: t.cancel()
        await asyncio.gather(*tasks,return_exceptions=True); self.db.close()
    async def menu(self,u,c):
        if self.allowed(u): await u.message.reply_text(self.live.status(),reply_markup=self.live.menu())
    async def callback(self,u,c):
        q=u.callback_query
        if not self.allowed(u): await q.answer('Нет доступа'); return
        await q.answer(); await self.live.panel(q,c)
    async def input(self,u,c):
        if not self.allowed(u): return
        a=c.user_data.pop('panel_action',None)
        if a: await self.live.input(a,u)
    async def error(self,u,c): logging.error('Telegram handler error: %s',type(c.error).__name__)

def main():
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s'); logging.getLogger('httpx').setLevel(logging.WARNING)
    diagnostic('v1.8 Official Stability: checking environment')
    for key in ('BOT_TOKEN','GROUP_ID','ADMIN_ID'):
        if not os.getenv(key,'').strip(): raise RuntimeError('Missing environment variable: '+key)
    int(os.environ['GROUP_ID']); int(os.environ['ADMIN_ID'])
    diagnostic('Importing Telegram and match modules')
    global Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, LiveMatch
    from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters
    from live_match import LiveMatch
    diagnostic('Opening SQLite and initializing engine')
    e=Engine(); diagnostic('SQLite OK; initializing Telegram application'); app=Application.builder().token(os.environ['BOT_TOKEN']).post_init(e.start).post_shutdown(e.stop).build()
    app.add_handler(CommandHandler(['start','help','status'],e.menu)); app.add_handler(CallbackQueryHandler(e.callback,pattern='^live')); app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND,e.input)); app.add_error_handler(e.error); app.run_polling()
if __name__=='__main__':
    diagnostic('BLUECORE v1.8 Official Stability process started')
    try:
        main()
    except Exception as exc:
        diagnostic(safe_error(exc))
        sys.exit(1)
