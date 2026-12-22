# -*- coding: utf-8 -*-
"""r164: 名前変更・移動・削除の Perforce への記録を «本物の p4d» で確かめる。

環境変数 MFM_P4_BIN に p4 / p4d のあるフォルダを入れた時だけ動く（空の試験用サーバーを
一時フォルダに作る。既存のサーバーには触らない）。無ければ何もせず合格。"""
import os, sys, subprocess, shutil, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
BIN = os.environ.get("MFM_P4_BIN", "")
if not BIN or os.name == "nt" or not os.path.exists(os.path.join(BIN, "p4d")):
    print("SKIP: MFM_P4_BIN なし\nALL OK")
    sys.stdout.flush()
    os._exit(0)
P4 = os.path.join(BIN, "p4")
R = tempfile.mkdtemp(prefix="mfm_p4live_"); W = R + "/ws"; os.makedirs(W); os.makedirs(R + "/srv")
os.environ.update(P4PORT="rsh:%s/p4d -r %s/srv -L log -i" % (BIN, R), P4USER="me", P4CLIENT="c1", HOME=R)
subprocess.run([BIN + "/p4d", "-r", R + "/srv", "-xu"], capture_output=True)


def p4(*a, inp=None):
    r = subprocess.run([P4, "-d", W, *a], capture_output=True, text=True, errors="replace", input=inp, cwd=W)
    return r.stdout + r.stderr


def opened():
    return sorted(l.replace("//depot/","").replace(" default change (text)","").replace("#1","").replace("#none","") for l in p4("opened").splitlines() if l.startswith("//"))
spec=p4("client","-o","c1"); spec="\n".join("Root: "+W if l.startswith("Root:") else l for l in spec.splitlines()); print(p4("client","-i",inp=spec).strip())
os.makedirs(W+"/d/sub"); os.makedirs(W+"/e")
N=["d/a.txt","d/b@2.txt","d/日本 語#1.txt","d/sub/s1.txt","d/sub/s2.txt","e/x.txt","e/y.txt"]
for f in N: open(W+"/"+f,"w").write(f)
for f in N: p4("add","-f",f)
print(p4("submit","-d","init").splitlines()[-1])
from core.integrations.p4_provider import P4Provider
from core.integrations.base import norm
from core.p4_record import P4Record
pv=P4Provider(); pv.p4=P4; pv.available=True; pv._conn_args=[]; pv._clients=[(norm(W),"c1",W)]; pv.info={"unicode":False}; pv._info_tried=True
bad=[]
def ck(c,m):
    print(("OK   " if c else "FAIL ")+m); 
    if not c: bad.append(m)
def reset():
    p4("revert","//..."); p4("sync","-f","//...")
    for r,_d,fs in os.walk(W):
        for f in fs:
            if "/".join([os.path.relpath(r,W),f]).lstrip("./") not in N: os.remove(os.path.join(r,f))
def edit(*fs):
    from core.p4_record import esc
    for f in fs: p4("edit",esc(f))
def case(name,opens,paths,pairs,want,base=W,undo_ok=True,adds=(),pre=None):
    reset()
    if pre: pre()
    edit(*opens)
    for f in adds: open(W+"/"+f,"w").write("n"); p4("add","-f",f)
    b4=opened(); L=lambda x: base+"/"+x
    rec=P4Record(pv).capture([L(p) for p in paths])
    real=[]; keep={}
    for s,t in pairs:
        if t is None: t2=R+"/trash_"+os.path.basename(s); shutil.rmtree(t2,ignore_errors=True)
        else: t2=t if t.startswith("/") else L(t)
        if t and os.path.isfile(t2): keep[t2]=open(t2).read(); os.remove(t2)
        os.makedirs(os.path.dirname(t2),exist_ok=True); os.rename(L(s),t2); real.append((L(s),None if t is None else t2,t2))
    ok=rec.apply([(a,b) for a,b,_ in real]); got=opened()
    ck(ok and got==sorted(want),"%s: 記録 %s %s"%(name,got if got!=sorted(want) else "",rec.errors))
    for a,_b,t2 in reversed(real): os.rename(t2,a)
    for k,v in keep.items(): open(k,"w").write(v)
    ok=rec.undo(); ck(ok and opened()==b4,"%s: 取り消し %s %s"%(name,opened() if opened()!=b4 else "",rec.errors))
    for a,_b,t2 in real:
        if os.path.isfile(t2): os.remove(t2)
        os.rename(a,t2)
    ok=rec.redo(); ck(ok and opened()==sorted(want),"%s: やり直し %s"%(name,rec.errors))
    if undo_ok:
        r=p4("submit","-d",name); 
        if want: ck("submitted" in r,"%s: サブミットできる %s"%(name,"" if "submitted" in r else r[-200:]))
        global N
    # 元へ戻す: サブミットした変更を取り消して初期状態へ
    p4("revert","//...")
    for ch in [l.split()[1] for l in p4("changes").splitlines()][:-1]:
        p4("obliterate","-y","//...@%s,%s"%(ch,ch))
        p4("change","-d","-f",ch)
    subprocess.run("rm -rf %s/*"%W,shell=True); p4("sync","-f","//...")
case("名前変更",["d/a.txt"],["d/a.txt"],[("d/a.txt","d/a2.txt")],["d/a.txt - move/delete","d/a2.txt - move/add"])
case("記号・日本語",["d/b@2.txt","d/日本 語#1.txt"],["d/b@2.txt","d/日本 語#1.txt"],[("d/b@2.txt","d/c%3.txt"),("d/日本 語#1.txt","d/新 名#2.txt")],
 ["d/b%402.txt - move/delete","d/c%253.txt - move/add","d/日本 語%231.txt - move/delete","d/新 名%232.txt - move/add"])
case("フォルダの名前変更",["d/sub/s1.txt","d/sub/s2.txt"],["d/sub"],[("d/sub","d/sub9")],["d/sub/s1.txt - move/delete","d/sub/s2.txt - move/delete","d/sub9/s1.txt - move/add","d/sub9/s2.txt - move/add"])
case("一部だけチェックアウト",["d/sub/s1.txt"],["d/sub"],[("d/sub","d/sub9")],["d/sub/s1.txt - move/delete","d/sub9/s1.txt - move/add"])
case("チェックアウトしていない",[],["d/a.txt"],[("d/a.txt","d/a2.txt")],[],undo_ok=False)
case("別フォルダへ移動",["d/a.txt"],["d/a.txt"],[("d/a.txt","e/a.txt")],["d/a.txt - move/delete","e/a.txt - move/add"])
case("上書き移動",["d/a.txt","e/x.txt"],["d/a.txt"],[("d/a.txt","e/x.txt")],["d/a.txt - delete","e/x.txt - edit"])
case("外へ移動",["d/a.txt"],["d/a.txt"],[("d/a.txt",R+"/out/a.txt")],["d/a.txt - delete"])
case("削除",["d/a.txt","d/b@2.txt"],["d/a.txt","d/b@2.txt"],[("d/a.txt",None),("d/b@2.txt",None)],["d/a.txt - delete","d/b%402.txt - delete"])
case("フォルダの削除",["d/sub/s1.txt","d/sub/s2.txt"],["d/sub"],[("d/sub",None)],["d/sub/s1.txt - delete","d/sub/s2.txt - delete"])
case("追加中の名前変更",[],["d/n.txt"],[("d/n.txt","d/n2.txt")],["d/n2.txt - add"],adds=["d/n.txt"])
case("追加中の削除",[],["d/n.txt"],[("d/n.txt",None)],[],adds=["d/n.txt"],undo_ok=False)
def mv():
    p4("edit","d/a.txt"); p4("move","d/a.txt","d/m.txt")
case("名前変更済みをもう一度",[],["d/m.txt"],[("d/m.txt","d/m2.txt")],["d/a.txt - move/delete","d/m2.txt - move/add"],pre=mv)
case("名前変更済みを削除",[],["d/m.txt"],[("d/m.txt",None)],["d/a.txt - delete"],pre=mv)
os.symlink(W,R+"/link")
case("リンク越しの名前変更",["d/a.txt"],["d/a.txt"],[("d/a.txt","d/a2.txt")],["d/a.txt - move/delete","d/a2.txt - move/add"],base=R+"/link")
case("リンク越しの削除",["d/sub/s1.txt"],["d/sub"],[("d/sub",None)],["d/sub/s1.txt - delete"],base=R+"/link")

def predel():
    p4("edit","d/a.txt","e/x.txt"); p4("revert","-k","e/x.txt"); p4("delete","-k","e/x.txt"); os.remove(W+"/e/x.txt")
case("消した名前へ付け替え",[],["d/a.txt"],[("d/a.txt","e/x.txt")],["d/a.txt - delete","e/x.txt - edit"],pre=predel)
def bak():
    p4("edit","d/a.txt","e/x.txt"); os.rename(W+"/d/a.txt",W+"/d/a_old.txt"); p4("move","-k","d/a.txt","d/a_old.txt")
case("バックアップ名にした後、同じ名前へ",[],["e/x.txt"],[("e/x.txt","d/a.txt")],["d/a.txt - edit","d/a_old.txt - add","e/x.txt - delete"],pre=bak)
case("一括: 中のファイル→フォルダ",["d/sub/s1.txt","d/sub/s2.txt"],["d/sub/s1.txt","d/sub"],[("d/sub/s1.txt","d/sub/t1.txt"),("d/sub","d/sub9")],["d/sub/s1.txt - move/delete","d/sub/s2.txt - move/delete","d/sub9/s2.txt - move/add","d/sub9/t1.txt - move/add"])
case("一括: 順送り",["d/a.txt","d/b@2.txt"],["d/b@2.txt","d/a.txt"],[("d/b@2.txt","d/c.txt"),("d/a.txt","d/b@2.txt")],["d/a.txt - delete","d/b%402.txt - edit","d/c.txt - add"])
# リンク自体の削除ではリンク先に触らない
reset(); p4("edit","d/a.txt"); os.symlink(W+"/d",R+"/ln"); rec=P4Record(pv).capture([R+"/ln"]); ck(not rec.items,"リンク自体の操作では記録しない")
# サーバーにだけある名前
reset(); p4("sync","d/b@2.txt#0".replace("@","%40")); p4("edit","d/a.txt"); rec=P4Record(pv).capture([W+"/d/a.txt"]); os.rename(W+"/d/a.txt",W+"/d/b@2.txt"); ok=rec.apply([(W+"/d/a.txt",W+"/d/b@2.txt")])
ck(not ok and opened()==["d/a.txt - edit"],"サーバーにだけある名前は失敗として知らせ、記録は変えない %s"%rec.errors); os.remove(W+"/d/b@2.txt")
# 変更リストを保つ
reset(); s=p4("change","-o").replace("<enter description here>","cl"); cl=p4("change","-i",inp=s).split()[1]
p4("edit","-c",cl,"d/a.txt"); rec=P4Record(pv).capture([W+"/d/a.txt"]); os.rename(W+"/d/a.txt",R+"/k"); rec.apply([(W+"/d/a.txt",None)])
ck("change %s"%cl in p4("opened"),"削除しても変更リストを保つ"); os.rename(R+"/k",W+"/d/a.txt"); rec.undo()
ck("edit change %s"%cl in p4("opened"),"取り消しでも変更リストを保つ "+p4("opened"))
shutil.rmtree(R, ignore_errors=True)
print("ALL OK" if not bad else "FAILED %d"%len(bad))
sys.stdout.flush(); os._exit(1 if bad else 0)
