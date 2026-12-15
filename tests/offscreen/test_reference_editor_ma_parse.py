"""リファレンスエディタの .ma 読み取り（2026-12-15）。

Maya が保存する .ma には同じリファレンスが «file -rdi 1 …» と «file -r …» の
2 回出てくる。以前は 2 重に並び、Namespace とノード名が取れず、
アンロード（-dr 1）も «ロード済» になっていた。"""
import os, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

MA = '''//Maya ASCII 2026 scene
requires maya "2026";
file -rdi 1 -ns "hero" -rfn "heroRN" -op "v=0;" -typ "mayaBinary" "D:/Work/SF/assets/chr/Hero/Hero_rig.mb";
file -rdi 2 -ns "acc" -rfn "hero:accRN" -typ "mayaAscii" "D:/Work/SF/assets/chr/Hero/acc.ma";
file -rdi 1 -ns "bag" -dr 1 -rfn "bagRN" -typ "mayaBinary" "D:/Work/SF/assets/prop/Bag/Bag;v2.mb";
file -r -ns "hero" -dr 1 -rfn "heroRN" -op "v=0;" -typ "mayaBinary" "D:/Work/SF/assets/chr/Hero/Hero_rig.mb";
file -r -ns "bag" -dr 1 -rfn "bagRN" -typ "mayaBinary" "D:/Work/SF/assets/prop/Bag/Bag;v2.mb";
file -r -ns "cam"
\t\t -rfn "camRN" -typ "mayaAscii" "D:/Work/SF/assets/cam/cam_default.ma";
createNode transform -n "root";
'''
# 上の hero は -dr 1 を r 側にも付けて «アンロード» の例にする


def main():
    from core.compat import QApplication
    app = QApplication.instance() or QApplication([])
    from ui.reference_editor import ReferenceEditor
    d = tempfile.mkdtemp()
    p = os.path.join(d, "shot.ma")
    with open(p, "w", encoding="utf-8") as f:
        f.write(MA)
    es = ReferenceEditor._parse_ma_file(p)
    got = [(e.ref_node, e.namespace, e.path, e.loaded) for e in es]
    exp = [("heroRN", "hero", "D:/Work/SF/assets/chr/Hero/Hero_rig.mb", False),
           ("bagRN", "bag", "D:/Work/SF/assets/prop/Bag/Bag;v2.mb", False),
           ("camRN", "cam", "D:/Work/SF/assets/cam/cam_default.ma", True)]
    assert got == exp, got
    # «file -r» が無い古い形（宣言だけ）でも、深さ 1 の宣言から並べる
    with open(p, "w", encoding="utf-8") as f:
        f.write(MA.split("file -r -ns")[0])
    es = ReferenceEditor._parse_ma_file(p)
    assert [(e.ref_node, e.namespace, e.loaded) for e in es] == [("heroRN", "hero", True), ("bagRN", "bag", False)], \
        [(e.ref_node, e.namespace, e.loaded) for e in es]
    print("ALL OK")


if __name__ == "__main__":
    main()
