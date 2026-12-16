"""No extraction, directory selection, batch LBA relocation and copy integrity."""
import hashlib
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch
from PyQt5.QtCore import Qt,QMimeData,QPointF,QTimer
from PyQt5.QtGui import QDropEvent
from PyQt5.QtWidgets import QApplication,QMessageBox,QFileDialog
from direct_gui import Disc,DirectEditor,Task,save_copy,open_direct
from iso_import import find_reader
from lba_editor import MIME,arrange
from udf_writer import Image,BLOCK
import gui


def digest(path):
    return hashlib.sha256(path.read_bytes()).digest()


def run():
    app=QApplication.instance() or QApplication([])
    app.setStyle('Fusion')
    app.setStyleSheet(gui.STYLE)
    win=gui.Window()
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp)
        original=base/'源.iso'
        files=[]
        for i,name in enumerate(['驱动/Linux/显卡.run','说明.txt','驱动/Linux/mesa.rpm','驱动/Windows/安装.exe','其他/资料.pdf','空文件']):
            f=base/str(i)
            f.write_bytes(bytes([i+10])*(i*BLOCK+123 if i!=5 else 0))
            files.append((f,name,f.stat().st_size))
        with original.open('wb') as f:
            Image('原卷名',files,20000).write(f)
        before=digest(original)
        with patch('iso_import.find_reader',side_effect=AssertionError('must not extract')):
            d=Disc(original)
            assert not d.reason and d.native
            copy=base/'原样.iso'
            task=Task()
            save_copy(task,d,copy,d.starts)
            assert before==digest(copy)
            editor=DirectEditor(win,d)
            editor.setAttribute(Qt.WA_DontShowOnScreen)
            editor.show()
            app.processEvents()
            tree=editor.table
            tree.clearSelection()
            tree.folders['驱动'].setSelected(True)
            tree.folders['驱动/Linux'].setSelected(True)
            tree.rows[d.names.index('其他/资料.pdf')].setSelected(True)
            assert len(editor.selected)==4,editor.selected
            editor.medium.setCurrentText('BD128')
            canvas=editor.canvas
            mime=QMimeData()
            mime.setData(MIME,b'0')
            p=list(canvas.strips())[2][0].center()
            canvas.dropEvent(QDropEvent(QPointF(p),Qt.CopyAction,mime,Qt.LeftButton,Qt.NoModifier))
            assert all(editor.points[1]<=editor.starts[i]<editor.points[2] for i in editor.selected)
            editor.undo()
            assert editor.starts==d.starts
            editor.pos.setText('980')
            editor.manual()
            cursor=980
            for i in sorted(editor.selected,key=d.starts.__getitem__):
                assert editor.starts[i]==cursor
                cursor+=d.sizes[i]
            moved=base/'移动.iso'
            with patch.object(QFileDialog,'getSaveFileName',return_value=(str(moved),'')),patch.object(QMessageBox,'information'),patch.object(QMessageBox,'warning') as warn:
                editor.accept()
                assert not warn.called,warn.call_args
            out=Disc(moved)
            assert out.names==d.names and out.dirs==d.dirs and out.starts==editor.starts
            assert out.first==d.first
            assert digest(original)==before
            assert not any(x.startswith(('data/','_INDEX/')) for x in out.names)
            target=base/'重排.iso'
            starts=arrange(out.starts,out.sizes,out.first,out.stop,move=({0,2},out.first),locked=out.locked)
            save_copy(task,out,target,starts)
            assert Disc(target).starts==starts
            def close():
                dlg=win.findChild(DirectEditor)
                if not dlg or not dlg.isVisible():
                    QTimer.singleShot(20,close)
                else:
                    dlg.reject()
            editor.setParent(None)
            QTimer.singleShot(30,close)
            open_direct(win,original)
        for n,target in enumerate((moved,base/'重排.iso')):
            dest=base/f'check{n}'
            subprocess.run([find_reader(),'x',str(target),'-o'+str(dest)],check=True,stdout=subprocess.PIPE)
            for source,name,_ in files:
                assert digest(dest/name)==digest(source)
        assert not list(base.glob('*.part'))
        print('Direct open, byte-identical copy, tree and group drag, undo, multiple moves, independent extraction passed')


if __name__=='__main__':
    run()
