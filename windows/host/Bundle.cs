using System.IO.Compression;
using System.Security.Cryptography;
using System.Text.Json;

static class Bundle {
    static Stream Resource(string name) =>
        typeof(Bundle).Assembly.GetManifestResourceStream("Cutnote."+name)
            ?? throw new InvalidDataException("The application download is incomplete.");

    static bool Verified(string root, Dictionary<string,string> files) {
        if (!Directory.Exists(root)) return false;
        var directories = new Stack<string>();
        directories.Push(root);
        var count = 0;
        while (directories.TryPop(out var directory)) {
            if ((File.GetAttributes(directory) & FileAttributes.ReparsePoint) != 0) return false;
            foreach (var path in Directory.EnumerateFileSystemEntries(directory)) {
                var flags = File.GetAttributes(path);
                if ((flags & FileAttributes.ReparsePoint) != 0) return false;
                if ((flags & FileAttributes.Directory) != 0) {
                    directories.Push(path);
                    continue;
                }
                var name = Path.GetRelativePath(root, path).Replace('\\','/');
                if (!files.TryGetValue(name, out var expected)) return false;
                using var stream = File.OpenRead(path);
                if (Convert.ToHexStringLower(SHA256.HashData(stream)) != expected) return false;
                count++;
            }
        }
        return count == files.Count;
    }

    public static string Open(string data) {
        using var manifest = Resource("Manifest");
        var id = Convert.ToHexStringLower(SHA256.HashData(manifest))[..20];
        manifest.Position = 0;
        var files = JsonSerializer.Deserialize<Dictionary<string,string>>(manifest)!;
        var parent = Path.Combine(data,"Runtime");
        Directory.CreateDirectory(parent);
        var root = Path.Combine(parent,id);
        if (Verified(root,files)) return root;
        var stage = Path.Combine(parent,Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(stage);
        try {
            using var bytes = Resource("Payload");
            using var zip = new ZipArchive(bytes,ZipArchiveMode.Read);
            foreach (var entry in zip.Entries) {
                if (!files.ContainsKey(entry.FullName))
                    throw new InvalidDataException("Unexpected file in this build.");
            }
            zip.ExtractToDirectory(stage);
            if (!Verified(stage,files)) throw new InvalidDataException("Cutnote failed verification. Download a fresh copy.");
            // Preserve an unexpected cache for diagnosis. Never replace the user's workspace.
            if (Directory.Exists(root)) Directory.Move(root,root+".old-"+Guid.NewGuid().ToString("N"));
            Directory.Move(stage,root);
            return root;
        } finally {
            if (Directory.Exists(stage)) Directory.Delete(stage,true);
        }
    }
}
