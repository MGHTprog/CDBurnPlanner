import csv
import sys
from pathlib import Path
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QAbstractTableModel, QModelIndex
from PyQt5.QtGui import QColor, QIcon, QPixmap, QPainter, QConicalGradient
from PyQt5.QtWidgets import (
    QApplication, QWidget, QLabel, QLineEdit, QComboBox, QSpinBox, QCheckBox,
    QPushButton, QHBoxLayout, QVBoxLayout, QFormLayout, QStackedWidget,
    QFileDialog, QMessageBox, QTabWidget, QTableView, QHeaderView, QProgressBar,
    QAbstractItemView, QSplitter, QScrollArea
)
import disc_planner as dp
from iso_gui import IsoDialog
from iso_import import Importer
from direct_gui import open_direct
from PyQt5.QtWidgets import QProgressDialog
from disc_picker import Picker


def amount(n):
    for i, unit in enumerate(('B', 'KiB', 'MiB', 'GiB', 'TiB')):
        if n < 1024 or i == 4:
            return f'{n:,.2f} {unit}' if i else f'{n:,} B'
        n /= 1024


def calculate(folder, stock, goal, reserve, modes, seconds, weights, check, dm=False):
    root = Path(folder).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError('请选择文件夹')
    files = dp.scan(root, weights, check)
    w = dp.planning_weights(files,reserve)
    preference = None
    if goal == 'smart':
        choices = dp.smart_stock(stock,reserve,dm)
        media = sorted(choices,key=lambda m:-m[1])
        preference = [choices.index(m) for m in media]
    else:
        media = dp.inventory(stock, reserve, goal, dm) if isinstance(stock, str) else [stock]
    if reserve is None:
        # Each volume carries the complete searchable set and its own checks.
        # Use spare room in the base margin before taking extra sectors.
        estimate = 16*1024 + sum(170+4*len(name.encode('utf-8')) for name,_,_ in files)
        def adjusted(row):
            raw,usable,count,price,key = row
            spare = max(0,raw-usable*dp.SECTOR-1700*1024)
            extra = max(0,estimate-spare+dp.SECTOR-1)//dp.SECTOR
            return raw,usable-extra,count,price,key
        media = [adjusted(m) for m in media]
        if media[-1][1]<=0:
            raise ValueError('目录索引估算超出盘型可用容量，请调整盘型或分批归档。')
    cap = media[0][1]
    if max(w) > cap:
        name, n, _ = files[w.index(max(w))]
        raise ValueError(f'单个文件超过最大可用容量 {amount(cap)}\n{name}（{amount(n)}）')
    results = []
    if not isinstance(stock, str):
        seq = dp.ordered(w, cap)
    for mode in modes:
        if isinstance(stock, str):
            plan, proven = dp.mixed(w, media, goal, mode, seconds, preference)
            if not plan:
                results.append((mode, '库存不足' if proven else '搜索未完成，尚未找到方案', []))
                continue
            status = '已确认最优' if proven else '可行方案，未确认最优'
            if all(media[i][3] is not None for i, _ in plan):
                status += f'   ·   总价 {sum(media[i][3] for i, _ in plan)}'
        else:
            groups, low = (seq, len(seq)) if mode == 'ordered' else dp.free(w, cap, seconds, seq)
            plan = [(0, g) for g in groups]
            count = stock[2]
            status = '库存充足' if len(plan) <= count else (
                f'还缺 {len(plan)-count} 张' if low == len(plan) else
                ('库存不足' if low > count else '库存是否足够待确认'))
            status += '   ·   已确认最少盘数' if low == len(plan) else f'   ·   至少需 {low} 张'
        rows = []
        for i, group in plan:
            used = sum(files[x][2] for x in group) * dp.SECTOR
            left = (media[i][1]-sum(w[x] for x in group))*dp.SECTOR
            rows.append((media[i][4], used, used+left, sorted(group), media[i][0]))
        if preference is not None:
            from collections import Counter
            counts = Counter(r[0] for r in rows)
            status += '   ·   空余 ' + amount(sum(r[2]-r[1] for r in rows))
            status += '\n' + '  +  '.join(f'{key} × {n}' for key,n in counts.items())
        results.append((mode, f'{len(rows)} 张   ·   {status}', rows))
    return root, files, results


class Worker(QThread):
    ready = pyqtSignal(object)
    failed = pyqtSignal(str)

    def run(self):
        try:
            self.ready.emit(calculate(*self.args))
        except Exception as e:
            self.failed.emit(str(e) or type(e).__name__)


def disc(n):
    pix = QPixmap(n, n)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(n/100, n/100)
    p.setPen(Qt.NoPen)
    gradient = QConicalGradient(50, 50, 12)
    for i, color in enumerate(['#3371ee','#96e7fc','#5268ec','#2346bf','#64d9d6','#3371ee']):
        gradient.setColorAt(i/5, QColor(color))
    p.setBrush(gradient)
    p.drawEllipse(1, 1, 98, 98)
    p.setBrush(QColor(255,255,255,120))
    p.drawEllipse(29,29,42,42)
    p.setCompositionMode(QPainter.CompositionMode_Clear)
    p.drawEllipse(37,37,26,26)
    p.end()
    return pix


class TableModel(QAbstractTableModel):
    def __init__(self, headers, rows, getter):
        super().__init__()
        self.headers, self.rows, self.getter = headers, rows, getter

    def rowCount(self, parent=QModelIndex()):
        return len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(self.headers)

    def headerData(self, col, orientation, role):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.headers[col]

    def data(self, idx, role):
        if role in (Qt.DisplayRole, Qt.ToolTipRole):
            return self.getter(idx.row(), self.rows[idx.row()])[idx.column()]


def table(headers, rows, getter, widths):
    t = QTableView()
    t.source = TableModel(headers, rows, getter)
    t.setModel(t.source)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    t.verticalHeader().hide()
    t.verticalHeader().setDefaultSectionSize(34)
    t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    for i, width in enumerate(widths):
        if width:
            t.setColumnWidth(i, width)
        else:
            t.horizontalHeader().setSectionResizeMode(i, QHeaderView.Stretch)
    return t


def label(text, style='heading'):
    obj = QLabel(text)
    obj.setObjectName(style)
    obj.setTextFormat(Qt.PlainText)
    return obj


def button(text, fn):
    b = QPushButton(text)
    b.clicked.connect(fn)
    b.setCursor(Qt.PointingHandCursor)
    return b


def combo(values):
    box = QComboBox()
    box.addItems(values)
    return box


def number(value, minimum=1):
    box = QSpinBox()
    box.setRange(minimum, 999999)
    box.setValue(value)
    return box


MODES = {'ordered':'顺序分盘', 'free':'自由分盘'}


class Result(QWidget):
    def __init__(self, files, status, rows):
        super().__init__()
        self.rows = rows
        self.attachments=[{} for _ in rows]
        layout = QVBoxLayout(self)
        summary = label(status)
        summary.setWordWrap(True)
        layout.addWidget(summary)
        if not rows:
            layout.addStretch()
            return
        split = QSplitter(Qt.Vertical)
        layout.addWidget(split)
        t = table(['盘号','盘型','文件数','已用','剩余','使用率'], rows,
                  lambda i,r: (f'{i+1:02}', r[0], str(len(r[3])), amount(r[1]),
                               amount(r[2]-r[1]), f'{100*r[1]/r[2]:.2f}%'),
                  [60,0,76,110,110,80])
        split.addWidget(t)
        detail = QWidget()
        sub = QVBoxLayout(detail)
        sub.setContentsMargins(0,8,0,0)
        title = label('')
        sub.addWidget(title)
        listing = table(['相对路径','文件大小'], [], lambda i,x: (files[x][0], amount(files[x][1])), [0,120])
        sub.addWidget(listing)
        split.addWidget(detail)
        split.setSizes([180,260])

        def select(current, previous):
            j = current.row()
            margin = rows[j][4]//dp.SECTOR*dp.SECTOR - rows[j][2]
            title.setText(f'第 {j+1:02} 张  /  文件明细     ·     本盘预留 {amount(margin)}')
            model = listing.source
            model.beginResetModel()
            model.rows = rows[j][3]
            model.endResetModel()
            listing.scrollToTop()
        t.selectionModel().currentRowChanged.connect(select)
        t.selectRow(0)


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('光盘分盘助手')
        self.setWindowIcon(QIcon(disc(128)))
        self.resize(1080, 740)
        self.setMinimumSize(940, 580)
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22,16,22,14)
        layout.setSpacing(14)
        head = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(disc(36))
        head.addWidget(logo)
        head.addWidget(label('光盘分盘助手','brand'))
        head.addStretch()
        head.addWidget(label('只读扫描   /   不拆分文件   /   不执行刻录','muted'))
        layout.addLayout(head)
        self.source = QWidget()
        line = QHBoxLayout(self.source)
        line.setContentsMargins(0,0,0,0)
        self.path = QLineEdit()
        self.path.setAcceptDrops(False)
        self.path.setPlaceholderText('拖入文件夹或 ISO，也可粘贴源目录路径')
        line.addWidget(self.path)
        line.addWidget(button('选择文件夹',self.browse))
        line.addWidget(button('打开 ISO · 原样编辑',lambda:open_direct(self)))
        line.addWidget(button('导入并重建',self.import_iso))
        self.import_task=None
        layout.addWidget(self.source)
        body = QHBoxLayout()
        body.setSpacing(16)
        layout.addLayout(body,1)
        scroll = QScrollArea()
        scroll.setFixedWidth(336)
        scroll.setWidgetResizable(True)
        self.panel = QWidget()
        scroll.setWidget(self.panel)
        body.addWidget(scroll)
        side = QVBoxLayout(self.panel)
        side.setContentsMargins(16,16,16,16)
        side.setSpacing(12)
        side.addWidget(label('光盘设置'))
        self.kind = combo(['单一盘型','混合库存','智能分盘','拖放选盘'])
        side.addWidget(self.kind)
        stack = QStackedWidget()
        side.addWidget(stack)
        self.kind.currentIndexChanged.connect(stack.setCurrentIndex)
        single, mixed = QWidget(), QWidget()
        stack.addWidget(single)
        stack.addWidget(mixed)
        smart = QWidget()
        stack.addWidget(smart)
        drag_page = QWidget()
        stack.addWidget(drag_page)
        drag_form = QVBoxLayout(drag_page)
        drag_form.setContentsMargins(0,0,0,0)
        drag_form.addWidget(label('按已选库存智能分盘'))
        drag_form.addWidget(label('先少用盘，再减少空余。条件相同时，\n优先使用排在上面的盘型。','muted'))
        drag_form.addWidget(button('调整已选光盘',self.edit_discs))
        smart_form = QVBoxLayout(smart)
        smart_form.setContentsMargins(0,0,0,0)
        smart_form.addWidget(label('盘型优先顺序（从左到右）','muted'))
        self.priority = QLineEdit('128, 100, 50, 25')
        smart_form.addWidget(self.priority)
        smart_form.addWidget(label('先少用盘，再减少空余，同等时按优先级。\n默认不限张数，可填 128x2, 100x1。','muted'))
        form = QFormLayout(single)
        form.setContentsMargins(0,0,0,0)
        self.cap = combo([key for key in dp.PRESETS if key not in ('DVD-R','DVD+R','DVD')])
        self.cap.setEditable(True)
        self.cap.setCurrentText('BD128')
        self.count = number(4)
        form.addRow('盘型容量', self.cap)
        form.addRow('已有盘数', self.count)
        self.info = label('', 'muted')
        form.addRow(self.info)
        other = QVBoxLayout(mixed)
        other.setContentsMargins(0,0,0,0)
        self.stock = QLineEdit('BD128x4@30,BD25x1@3')
        other.addWidget(self.stock)
        other.addWidget(label('盘型 x 数量 @ 单价，用逗号分隔','muted'))
        self.goal = combo(['优先减少盘数','优先减少总容量','优先降低总价'])
        other.addWidget(self.goal)
        opts = QFormLayout()
        opts.setVerticalSpacing(10)
        self.reserve = QLineEdit()
        self.reserve.setPlaceholderText('自动（可输入固定值）')
        self.reserve.setToolTip('留空按容量预留 2 / 4 / 8 / 64 MiB，再估算文件和目录开销。\n手填如 4MiB 或 0 则所有盘统一使用该值。')
        self.mode = combo(['两种方案对比','顺序分盘','自由分盘'])
        self.mode.setToolTip('顺序分盘按路径自然排序，自由分盘允许打乱顺序。')
        self.seconds = number(15,0)
        self.seconds.setSuffix(' 秒 / 模式')
        opts.addRow('每盘预留',self.reserve)
        opts.addRow('分盘方式',self.mode)
        opts.addRow('搜索限时',self.seconds)
        side.addLayout(opts)
        self.dm = QCheckBox('BD 启用缺陷管理')
        self.dm.setToolTip('按 ECMA-421 预留备用区，仅用于估算，实际开关请在刻录软件中设置。')
        dm_line = QHBoxLayout()
        dm_line.addWidget(self.dm)
        dm_line.addStretch()
        dm_line.addWidget(button('容量表', self.show_bd))
        side.addLayout(dm_line)
        self.dm.toggled.connect(self.preview)
        self.kind.currentIndexChanged.connect(self.preview)
        self.cap.currentTextChanged.connect(self.preview)
        self.reserve.textChanged.connect(self.preview)
        self.preview()

        self.check = QCheckBox('检查模型分片完整性')

        side.addWidget(self.check)
        side.addStretch()
        run = button('开始分盘', self.start)
        run.setObjectName('primary')
        side.addWidget(run)
        self.card = QWidget()
        self.card.setObjectName('card')
        body.addWidget(self.card,1)
        right = QVBoxLayout(self.card)
        right.setContentsMargins(18,12,18,16)
        bar = QHBoxLayout()
        self.summary = label('分盘方案')
        bar.addWidget(self.summary)
        bar.addStretch()
        self.save = button('导出 CSV',self.export)
        self.save.setEnabled(False)
        bar.addWidget(self.save)
        self.iso = button('生成 ISO',self.open_iso)
        self.iso.setObjectName('primary')
        self.iso.setEnabled(False)
        bar.addWidget(self.iso)
        right.addLayout(bar)
        self.pages = QStackedWidget()
        right.addWidget(self.pages)
        empty = QWidget()
        center = QVBoxLayout(empty)
        center.setSpacing(14)
        center.addStretch()
        art = QLabel()
        art.setPixmap(disc(92))
        center.addWidget(art,0,Qt.AlignCenter)
        self.tip = label('选择文件夹开始规划')
        center.addWidget(self.tip,0,Qt.AlignCenter)
        self.hint = label('默认包含所有子目录，可对比顺序和自由分盘方案。','muted')
        center.addWidget(self.hint,0,Qt.AlignCenter)
        self.busy = QProgressBar()
        self.busy.setRange(0,0)
        self.busy.setFixedSize(220,5)
        self.busy.hide()
        center.addWidget(self.busy,0,Qt.AlignCenter)
        center.addStretch()
        self.pages.addWidget(empty)
        self.picker = Picker(disc(48))
        self.tabs = QTabWidget()
        self.pages.addWidget(self.tabs)
        self.pages.addWidget(self.picker)
        self.picker.changed.connect(self.clear)
        self.dm.toggled.connect(self.picker.refresh_catalog)
        self.tabs.currentChanged.connect(self.sync)
        layout.addWidget(label('按 2,048 字节扇区对齐。预设容量仅供参考，刻录前请核对实际可用空间和映像大小。','muted'))
        self.worker = Worker(self)
        self.worker.ready.connect(self.show_results)
        self.worker.failed.connect(self.error)
        self.worker.finished.connect(self.unlock)
        for field in (self.path,self.reserve,self.stock,self.priority):
            field.textChanged.connect(self.clear)
        for field in (self.mode,self.kind,self.goal,self.cap):
            field.currentTextChanged.connect(self.clear)
        for field in (self.count,self.seconds):
            field.valueChanged.connect(self.clear)
        for field in (self.check,self.dm):
            field.toggled.connect(self.clear)

        self.kind.setCurrentIndex(3)

    def edit_discs(self):
        self.pages.setCurrentWidget(self.picker)
        self.summary.setText('拖放选盘')
        self.save.setEnabled(False)
        self.iso.setEnabled(False)

    def show_bd(self):
        rows = ''.join(f'<tr><td>{key}</td><td>{amount(dp.capacity(key))}</td>'
                       f'<td>{amount(dp.capacity(key,True))}</td>'
                       f'<td>{dp.capacity(key,True)//dp.SECTOR:,}</td></tr>' for key in dp.DM_CLUSTERS)
        QMessageBox.information(self,'BD 缺陷管理参考容量',
            '<b>BD-R 数据容量（尚未扣除每盘预留）</b><br>'
            '<table cellspacing="9"><tr><th>盘型</th><th>关闭</th><th>启用</th><th>启用后扇区数</th></tr>'
            + rows + '</table>按 ECMA-421 附录 A 估算。实际启用请在刻录软件中设置。<br>'
            '自定义容量不扣备用区。实测扇区数可直接输入，例如 11826176s。')

    def preview(self):
        key = self.cap.currentText().strip().upper()
        self.dm.setEnabled(self.kind.currentIndex()!=0 or key in dp.DM_CLUSTERS)
        managed = self.dm.isChecked() and key in dp.DM_CLUSTERS
        try:
            raw = dp.capacity(key,managed)
            reserve = dp.parse_reserve(self.reserve.text())
            margin = dp.base_reserve(raw,reserve)
            space = (raw-margin)//2048*2048
            msg = f'每盘可用 {amount(space)}' if space > 0 else '容量须大于预留空间'
            if reserve is None and space > 0:
                msg = f'基础预留 {margin//2**20} MiB · 余 {amount(space)}'
                self.reserve.setPlaceholderText('自动 · 含文件及目录开销')
        except ValueError:
            msg = '请检查容量与预留格式'
        if self.cap.currentText() == 'DVD-RAM' and not msg.startswith('基础预留'):
            msg = '4.27 GiB  ·  ' + msg
        note = f'已扣备用区 {amount(dp.capacity(key)-dp.capacity(key,True))}，仅用于估算' if managed else '容量可直接输入，如 25GB、119GiB'
        self.info.setText(msg+'\n'+note)

    def dragEnterEvent(self, e):
        if not self.worker.isRunning() and e.mimeData().hasUrls() and len(e.mimeData().urls()) == 1:
            path = e.mimeData().urls()[0].toLocalFile()
            if path and (Path(path).is_dir() or path.lower().endswith('.iso')):
                e.acceptProposedAction()

    def dropEvent(self, e):
        if not e.mimeData().hasUrls():
            e.ignore()
            return
        path=e.mimeData().urls()[0].toLocalFile()
        if path.lower().endswith('.iso') and Path(path).is_file():
            open_direct(self,path)
        else:
            self.path.setText(path)
        e.acceptProposedAction()

    def browse(self):
        folder = QFileDialog.getExistingDirectory(self,'选择源文件夹')
        if folder:
            self.path.setText(folder)

    def import_iso(self,checked=False,paths=None):
        if self.import_task is not None:
            return
        if not paths:
            paths,_=QFileDialog.getOpenFileNames(self,'导入数据 ISO · 一份镜像对应一张盘','','ISO 镜像 (*.iso)')
        if not paths:
            return
        task=Importer(self,paths)
        self.import_task=task
        self.import_progress=QProgressDialog('正在读取 ISO 到临时目录…','取消',0,0,self)
        self.import_progress.setWindowTitle('导入 ISO')
        self.import_progress.setMinimumWidth(480)
        self.import_progress.setWindowModality(Qt.WindowModal)
        self.import_progress.canceled.connect(task.requestInterruption)
        task.progress.connect(self.import_progress.setLabelText)
        task.finished.connect(self.import_done)
        self.import_progress.show()
        task.start()

    def import_done(self):
        task=self.import_task
        canceled=self.import_progress.wasCanceled()
        self.import_progress.reset()
        self.import_progress.deleteLater()
        try:
            if canceled:
                return
            if task.error:
                QMessageBox.warning(self,'无法导入',task.error)
                return
            dlg=IsoDialog(self,task.result[2],task.result)
            dlg.originals=task.originals
            dlg.setWindowTitle('导入 ISO · 编辑后另存为 UDF 2.50 数据镜像')
            dlg.exec_()
            dlg.deleteLater()
        finally:
            if task.workspace:
                task.workspace.cleanup()
            task.deleteLater()
            self.import_task=None

    def open_iso(self):
        page=self.tabs.currentWidget()
        dlg = IsoDialog(self,page.rows)
        dlg.folders=page.attachments
        dlg.show_folders()
        dlg.exec_()
        dlg.deleteLater()

    def sync(self):
        self.iso.setEnabled(bool(self.tabs.currentWidget() and self.tabs.currentWidget().rows))
        page = self.tabs.currentWidget()
        self.save.setEnabled(bool(page and page.rows))

    def clear(self):
        self.pages.setCurrentIndex(0)
        self.summary.setText('分盘方案')
        while self.tabs.count():
            page = self.tabs.widget(0)
            self.tabs.removeTab(0)
            page.deleteLater()
        self.files = []
        if self.kind.currentIndex()==3:
            self.edit_discs()

    def start(self):
        folder = self.path.text().strip().strip('"')
        if not folder:
            self.browse()
            folder = self.path.text().strip()
            if not folder:
                return
        if folder.lower().endswith('.iso') and Path(folder).is_file():
            open_direct(self,folder)
            return
        try:
            reserve = dp.parse_reserve(self.reserve.text())
            goal = ('count','capacity','cost')[self.goal.currentIndex()]
            dm = self.dm.isChecked() and self.dm.isEnabled()
            if self.kind.currentIndex()==3:
                goal = 'smart'
                stock = self.picker.spec()
                if not stock:
                    raise ValueError('请先拖入或双击添加光盘。')
                dp.smart_stock(stock,reserve,dm)
            elif self.kind.currentIndex()==2:
                goal = 'smart'
                stock = self.priority.text()
                dp.smart_stock(stock,reserve,dm)
            elif self.kind.currentIndex()==1:
                stock = self.stock.text()
                dp.inventory(stock,reserve,goal,dm)
            else:
                key = self.cap.currentText().strip()
                raw = dp.capacity(key,dm)
                stock = (raw,(raw-dp.base_reserve(raw,reserve))//dp.SECTOR,self.count.value(),None,key)
                if stock[1] <= 0:
                    raise ValueError('请增加单盘容量或减少预留空间')
        except ValueError as exc:
            self.error(str(exc))
            return
        modes = (tuple(MODES),('ordered',),('free',))[self.mode.currentIndex()]
        self.worker.args = (folder,stock,goal,reserve,modes,self.seconds.value(),
                            False,self.check.isChecked(),dm)
        self.clear()
        self.pages.setCurrentIndex(0)
        self.panel.setEnabled(False)
        self.source.setEnabled(False)
        self.tip.setText('正在扫描并计算分盘方案…')
        self.busy.show()
        self.worker.start()

    def unlock(self):
        if self.kind.currentIndex()==3 and not self.tabs.count():
            self.edit_discs()
        self.panel.setEnabled(True)
        self.source.setEnabled(True)
        self.busy.hide()
        self.tip.setText('选择文件夹开始规划')

    def error(self, text):
        QMessageBox.warning(self,'无法完成分盘',text)

    def closeEvent(self, e):
        if self.import_task is not None:
            self.import_task.requestInterruption()
            e.ignore()
            return
        if self.worker.isRunning():
            self.tip.setText("计算结束后将自动退出")
            self.worker.finished.connect(self.close)
            e.ignore()
        else:
            e.accept()

    def show_results(self, data):
        self.root,self.files,plans = data
        self.summary.setText(f'{len(self.files):,} 个文件   ·   {amount(sum(f[1] for f in self.files))}')
        for mode,status,rows in plans:
            page = Result(self.files,status,rows)
            self.tabs.addTab(page, MODES[mode]+(f'   {len(rows)} 张' if rows else ''))
        if self.kind.currentIndex() in (2,3):
            def score(i):
                rows = plans[i][2]
                return (not rows,len(rows),sum(r[2] for r in rows))
            self.tabs.setCurrentIndex(min(range(len(plans)),key=score))
        self.pages.setCurrentIndex(1)
        self.sync()

    def export(self):
        name = self.tabs.tabText(self.tabs.currentIndex()).split()[0]
        target,_ = QFileDialog.getSaveFileName(self,'导出当前方案',name+'.csv','CSV 文件 (*.csv)')
        if not target:
            return
        try:
            path = Path(target).resolve()
            if path.is_relative_to(self.root) and path.exists():
                raise ValueError('不能覆盖源目录中的已有文件，请另选保存位置。')
            with path.open('w',encoding='utf-8-sig',newline='') as stream:
                write_csv(stream,self.files,self.tabs.currentWidget().rows)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self,'导出失败',str(e))
        else:
            QMessageBox.information(self,'导出完成',f'已保存到 {path}')


def write_csv(stream, files, rows):
    out = csv.writer(stream)
    out.writerow(['盘号','盘型','单盘可用字节','本盘已用字节','本盘剩余字节','相对路径','文件字节'])
    for i,(kind,used,cap,group,raw) in enumerate(rows,1):
        for x in group:
            name,n,_ = files[x]
            if name.startswith(('=','+','-','@','\t','\r')):
                name = "'" + name
            out.writerow([i,kind,cap,used,cap-used,name,n])


STYLE = """
QWidget {color:#22334e;font:14px "Microsoft YaHei UI";}
Window {background:#f0f4fa;}
#brand {font-size:22px;font-weight:bold;}
#heading {font-size:16px;font-weight:bold;}
#muted {color:#60728b;font-size:13px;}
#card,QScrollArea {background:white;border:1px solid #dce4ef;border-radius:12px;}
QScrollArea QWidget {background:white;}
QLineEdit,QComboBox,QSpinBox,QPushButton {background:white;border:1px solid #ced9e7;border-radius:6px;padding:6px 9px;min-height:21px;}
QComboBox QLineEdit,QSpinBox QLineEdit {border:0;padding:0;}
QPushButton {color:#235cc8;font-weight:bold;padding:6px 16px;}
QPushButton:hover {background:#eaf2ff;}
QPushButton:disabled {color:#94a4ba;}
QLineEdit:focus,QComboBox:focus,QSpinBox:focus {border-color:#3475ef;}
QPushButton#primary {background:#245fe5;color:white;border:none;min-height:31px;font-size:16px;}
QPushButton#primary:disabled {background:#a1b4d4;}
QPushButton#primary:hover {background:#164dc8;}
QTabWidget::pane {border:0;border-top:1px solid #dbe3f0;}
QTabBar::tab {background:white;padding:10px 18px;color:#546985;}
QTabBar::tab:selected {color:#205ede;border-bottom:3px solid #2564ee;font-weight:bold;}
QTableView {border:1px solid #e3eaf3;background:white;alternate-background-color:#f8fafd;selection-background-color:#deecff;selection-color:#174ba9;}
QHeaderView::section {background:#eef3fa;color:#465e7a;border:none;padding:7px 4px;}
QProgressBar::chunk {background:#2564ee;}
"""


if __name__ == '__main__':
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    app.setStyleSheet(STYLE)
    window = Window()
    window.show()
    sys.exit(app.exec_())




