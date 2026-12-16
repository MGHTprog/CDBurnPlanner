import tempfile,hashlib,json
from pathlib import Path
import gui,iso_gui,disc_folders
from iso_import import Importer
from PyQt5.QtWidgets import QApplication

a=QApplication([])
a.setStyle('Fusion')
a.setStyleSheet(gui.STYLE)
w=gui.Window()
w.grab().save('import_screen.png')
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    src=root/'src'
    src.mkdir()
    files=[('一.zip',3,1),('二.zip',4,1)]
    for name,n,_ in files:
        (src/name).write_bytes(bytes(range(n)))
    rows=[('CD',2048,0,[i],736970752) for i in range(2)]
    def generate(jobs):
        writer=iso_gui.Writer()
        writer.jobs=jobs
        writer.run()
        assert len(writer.completed)==2
        return writer.completed
    images=generate(iso_gui.jobs_for(src,files,rows,[x[0] for x in files],'原始',-1,root))
    before=[hashlib.sha256(p.read_bytes()).hexdigest() for p in images]
    t=Importer(None,[str(x) for x in images])
    t.run()
    assert not t.error,t.error
    dlg=iso_gui.IsoDialog(w,t.result[2],t.result)
    folders=[]
    for i,keys in enumerate([['par','tool'],['dupe','tool']]):
        settings={}
        for key in keys:
            data=root/f'第{i+1}盘{key}'
            (data/'子目录').mkdir(parents=True)
            (data/'子目录'/'内容.bin').write_bytes(bytes([i+10])*10)
            settings[key]=str(data)
        dlg.which.setCurrentIndex(i)
        dialog=disc_folders.FolderDialog(dlg,settings)
        dlg.folders[i]=dialog.values()
        dlg.show_folders()
        folders.append(settings)
    dlg.which.setCurrentIndex(0)
    assert dlg.description.text()=='par、tool'
    dlg.which.setCurrentIndex(1)
    assert dlg.description.text()=='dupe、tool'
    dlg.grab().save('import_iso.png')
    dialog.grab().save('folders.png')
    new=generate(iso_gui.jobs_for(dlg.root,dlg.files,dlg.rows,dlg.model.paths,'新盘',-1,root,
                 sha=True,folders=dlg.folders,sources=dlg.sources))
    t2=Importer(None,[str(x) for x in new])
    t2.run()
    assert not t2.error,t2.error
    for i in range(2):
        disk=t2.result[0]/str(i)
        assert set(t2.result[4][i])==set(folders[i])
        assert (disk/'data'/files[i][0]).read_bytes()==(src/files[i][0]).read_bytes()
        assert not (disk/'data/data').exists()
        index=disk/'_INDEX'
        listing=(index/'index.html').read_text(encoding='utf8')
        assert 'par/子目录' in listing and 'dupe/子目录' in listing
        for key in folders[i]:
            dest=key+'/子目录/内容.bin'
            b=(disk/dest).read_bytes()
            assert b==bytes([i+10])*10
            assert hashlib.sha256(b).hexdigest()+'  '+dest in (index/'SHA256SUMS.txt').read_text(encoding='utf8')
    assert before==[hashlib.sha256(p.read_bytes()).hexdigest() for p in images]
    t.workspace.cleanup()
    t2.workspace.cleanup()
    print('ISO import + per disc folders + reimport + checksum OK')
