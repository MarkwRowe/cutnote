using System.Diagnostics;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text.Json;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
class Desktop : Form {
    readonly WebView2 view = new(){ Dock=DockStyle.Fill };
    Process? engine;
    readonly bool check;
    bool closeApproved, checkingClose;
    readonly Label loading = new() { Dock=DockStyle.Fill, TextAlign=ContentAlignment.MiddleCenter,
        Text="Opening Cutnote…", Font=new Font("Segoe UI",16), ForeColor=Color.FromArgb(255,187,152) };
    readonly string data=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"CutnotePrivate");
    [STAThread] static void Main(string[] args){
        ApplicationConfiguration.Initialize();
        using var mutex=new Mutex(true, args.Contains("--check") ? @"Local\CutnoteCheck" : @"Local\CutnotePrivateWindowsPreview",out bool owned);
        if(!owned){if(!args.Contains("--check"))MessageBox.Show("Cutnote is already running.","Cutnote");Environment.ExitCode=3;return;}
        Application.Run(new Desktop(args.Contains("--check")));
    }
    Desktop(bool test){
        check=test;
        Text="Cutnote";
        Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        if(check)data=Path.Combine(Environment.CurrentDirectory,"CheckData");
        Width=1440;Height=940;MinimumSize=new Size(1000,700);
        BackColor=Color.FromArgb(37,38,41);Controls.Add(view);Controls.Add(loading);loading.BringToFront();
        if(check){ShowInTaskbar=false;Opacity=0;}
        Shown+=async(_,_)=>{try{await Start();}catch(Exception ex){Fail(ex.Message);}};
        FormClosing+=ConfirmClose;
        FormClosed+=(_,_)=>{if(engine!=null&&!engine.HasExited){engine.StandardInput.Close();if(!engine.WaitForExit(2500))engine.Kill(true);}};
    }
    async void ConfirmClose(object? sender,FormClosingEventArgs e){
        if(check || closeApproved || e.CloseReason!=CloseReason.UserClosing || view.CoreWebView2==null)return;
        e.Cancel=true;
        if(checkingClose)return;
        checkingClose=true;
        try{
            string? warning;
            try{
                var state=await view.CoreWebView2.ExecuteScriptAsync("window.cutnoteCloseWarning?.() ?? ''").WaitAsync(TimeSpan.FromSeconds(3));
                warning=JsonSerializer.Deserialize<string>(state);
            }catch{warning="Cutnote could not verify whether your changes were saved.";}
            if(IsDisposed)return;
            if(!string.IsNullOrEmpty(warning) && MessageBox.Show(this,warning+"\n\nClose Cutnote anyway?","Close Cutnote",MessageBoxButtons.YesNo,MessageBoxIcon.Warning,MessageBoxDefaultButton.Button2)!=DialogResult.Yes)return;
            closeApproved=true;
            BeginInvoke(new Action(Close));
        }finally{checkingClose=false;}
    }
    void Fail(string reason){
        Environment.ExitCode=1;
        if(check)File.WriteAllText(Path.Combine(Environment.CurrentDirectory,"check.log"),reason);
        else MessageBox.Show(reason,"Cutnote could not start");
        Close();
    }
    static bool HasRuntime(){
        try{return !string.IsNullOrEmpty(CoreWebView2Environment.GetAvailableBrowserVersionString());}
        catch(WebView2RuntimeNotFoundException){return false;}
    }
    async Task Start(){
        var root=await Task.Run(()=>Bundle.Open(data));
        if(IsDisposed)return;
        if(!HasRuntime()){
            if(check)throw new Exception("Microsoft WebView2 is missing.");
            if(MessageBox.Show(this,"Cutnote needs Microsoft Edge WebView2 to display the editor. Install it from Microsoft now? This requires internet access.","Set up Cutnote",MessageBoxButtons.YesNo,MessageBoxIcon.Information)!=DialogResult.Yes){Close();return;}
            loading.Text="Installing Microsoft WebView2…";
            using var setup=Process.Start(new ProcessStartInfo(Path.Combine(root,"WebView2Setup.exe"),"/silent /install"){UseShellExecute=false,WorkingDirectory=root})!;
            await setup.WaitForExitAsync();
            if(IsDisposed)return;
            if(!HasRuntime()) throw new Exception("WebView2 setup did not finish. Check your internet connection and reopen Cutnote.");
        }
        loading.Text="Opening your library…";
        var app=Path.Combine(root,"app");
        var py=Path.Combine(root,"python","python.exe");
        var psi=new ProcessStartInfo(py,"-I -B -c \"import os,sys;sys.path.insert(0,os.getcwd());import private_session;private_session.serve()\""){
            WorkingDirectory=app,UseShellExecute=false,CreateNoWindow=true,RedirectStandardInput=true,RedirectStandardOutput=true,RedirectStandardError=true
        };
        psi.Environment["PATH"]=Environment.SystemDirectory+";"+Environment.GetFolderPath(Environment.SpecialFolder.Windows);
        psi.Environment["CUTNOTE_ROOT"]=check?Path.Combine(Environment.CurrentDirectory,"TestWorkspace"):Path.Combine(data,"Workspace");
        engine=Process.Start(psi)!;
        var errors=engine.StandardError.ReadToEndAsync();
        var line=await engine.StandardOutput.ReadLineAsync().WaitAsync(TimeSpan.FromSeconds(60));
        if(IsDisposed)return;
        if(line==null)throw new Exception("Cutnote could not open your workspace. Check available space and folder access. "+(check?await errors:""));
        using var obj=JsonDocument.Parse(line);
        string Field(string key)=>obj.RootElement.GetProperty(key).GetString()!;
        string origin=Field("url"), secret=Field("token"), pin=Field("pin");
        var uri=new Uri(origin);
        if(uri.Scheme!="https"||uri.Host!="127.0.0.1")throw new Exception("Unexpected service address.");
        bool Local(string url)=>url.StartsWith(origin+"/",StringComparison.Ordinal);
        var env=await CoreWebView2Environment.CreateAsync(null,Path.Combine(check?Environment.CurrentDirectory:data,"WebView"));
        var opt=env.CreateCoreWebView2ControllerOptions(); opt.IsInPrivateModeEnabled=true;
        await view.EnsureCoreWebView2Async(env,opt);
        var core=view.CoreWebView2;
        core.Settings.AreDevToolsEnabled=false;
        core.Settings.AreHostObjectsAllowed=false;
        core.Settings.IsWebMessageEnabled=false;
        core.Settings.AreDefaultContextMenusEnabled=false;
        core.Settings.IsPasswordAutosaveEnabled=false;
        core.Settings.IsGeneralAutofillEnabled=false;
        core.Settings.AreBrowserAcceleratorKeysEnabled=false;
        core.NewWindowRequested+=(_,e)=>e.Handled=true;
        core.NavigationStarting+=(_,e)=>e.Cancel=!Local(e.Uri);
        core.PermissionRequested+=(_,e)=>e.State=CoreWebView2PermissionState.Deny;
        core.ServerCertificateErrorDetected+=(_,e)=>{
            e.Action=CoreWebView2ServerCertificateErrorAction.Cancel;
            if(!Local(e.RequestUri)||e.ErrorStatus!=CoreWebView2WebErrorStatus.CertificateIsInvalid)return;
            var cert=X509Certificate2.CreateFromPem(e.ServerCertificate.ToPemEncoding());
            if(cert.GetCertHashString(HashAlgorithmName.SHA256).Equals(pin,StringComparison.OrdinalIgnoreCase))
                e.Action=CoreWebView2ServerCertificateErrorAction.AlwaysAllow;
        };
        core.AddWebResourceRequestedFilter("*",CoreWebView2WebResourceContext.All,CoreWebView2WebResourceRequestSourceKinds.All);
        core.WebResourceRequested+=(_,e)=>{
            if(Local(e.Request.Uri))e.Request.Headers.SetHeader("X-Desktop-Key",secret);
            else if(!e.Request.Uri.StartsWith("blob:"+origin+"/")&&!e.Request.Uri.StartsWith("data:"))
                e.Response=env.CreateWebResourceResponse(null,403,"Blocked","");
        };
        core.NavigationCompleted+=async(_,e)=>{
            try{
                if(!e.IsSuccess){Fail("Local connection failed. "+e.WebErrorStatus);return;}
                loading.Visible=false;
                if(!check)return;
                await Task.Delay(1800);
                string result=await core.ExecuteScriptAsync("document.getElementById('title')?.textContent");
                if(result=="null"||result.Contains("Opening library")){Fail("Editor did not load. "+result);return;}
                foreach(var mode in new[]{"dark","light"}){
                    if(mode=="light")await core.ExecuteScriptAsync("document.getElementById('theme').click()");
                    await Task.Delay(500);
                    using var png=File.Create("editor-"+mode+".png");
                    await core.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,png);
                }
                File.WriteAllText("check.log","Desktop loaded "+result+" with HTTPS and a per-launch key.");
                Close();
            }catch(Exception ex){Fail(ex.Message);}
        };
        core.Navigate(origin+"/");
    }
}
