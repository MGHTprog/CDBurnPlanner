using System;
using System.IO;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;

class IsoWriter {
    [DllImport("shlwapi.dll", CharSet=CharSet.Unicode, PreserveSig=false)]
    static extern void SHCreateStreamOnFileEx(string name, uint mode, uint attr, bool create, IStream template, out IStream stream);

    static void Write(string target, string label, int blocks) {
        dynamic image = Activator.CreateInstance(Type.GetTypeFromProgID("IMAPI2FS.MsftFileSystemImage"));
        image.FreeMediaBlocks = blocks;
        image.FileSystemsToCreate = 4;
        image.UDFRevision = 0x102;
        image.VolumeName = label;
        image.StageFiles = false;
        var dirs = new Dictionary<string,dynamic>(StringComparer.OrdinalIgnoreCase);
        dirs[""] = image.Root;
        string line;
        while ((line = Console.ReadLine()) != null) {
            var parts = line.Split('\t');
            string path = "";
            dynamic dir = dirs[path];
            var names = parts[1].Split('/');
            for (int j=0; j<names.Length-1; j++) {
                path += "/" + names[j];
                if (!dirs.ContainsKey(path)) {
                    dynamic child = image.CreateDirectoryItem(names[j]);
                    dir.Add(child);
                    dirs[path] = child;
                }
                dir = dirs[path];
            }
            IStream src;
            SHCreateStreamOnFileEx(parts[0], 0x20, 0, false, null, out src);
            dir.AddFile(names[names.Length-1],src);
        }
        dynamic result = image.CreateResultImage();
        if (result.TotalBlocks > blocks) throw new Exception("ISO 超出光盘容量，请增大预留后重新分盘。");
        IStream input = (IStream)result.ImageStream;
        long remaining = (long)result.TotalBlocks * result.BlockSize;
        byte[] buf = new byte[1048576];
        IntPtr got = Marshal.AllocHGlobal(4);
        try {
            using (var file = new FileStream(target,FileMode.CreateNew,FileAccess.Write)) {
                while (remaining>0) {
                    input.Read(buf,(int)Math.Min(remaining,buf.Length),got);
                    int n = Marshal.ReadInt32(got);
                    if (n<=0) throw new EndOfStreamException();
                    file.Write(buf,0,n);
                    remaining -= n;
                }
            }
        } finally { Marshal.FreeHGlobal(got); }
        GC.KeepAlive(image);
    }
    [STAThread]
    static int Main(string[] args) {
        Console.InputEncoding = new UTF8Encoding(false);
        Console.OutputEncoding = new UTF8Encoding(false);
        try { Write(args[0],args[1],int.Parse(args[2])); return 0; }
        catch(Exception e) { Console.Error.WriteLine(e.Message+" (0x"+e.HResult.ToString("X")+")"); return 1; }
    }
}
