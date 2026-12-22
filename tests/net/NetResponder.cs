// SDK-free port from Claude review v0.1.0; v9.3 title list uses WriteScalar.
// Methods marked VERBATIM are copied 1:1 from GitHub/citavi-file-bridge-v9.2/src/CitaviBridge.cs.in.
// Project operations are replaced by synthetic data; no Citavi assembly is referenced.
using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Xml;
using System.Collections.Generic;

public static class ReviewResponder
{
    public static string AllowedName = "", AllowedProjectType = "";
    public static string Mode = "normal";

    // VERBATIM (CitaviBridge.cs.in:42-52)
    public static void AtomicSave(XmlDocument doc,string path) {
        string temp=path+"."+Guid.NewGuid().ToString("N")+".tmp";
        if(Path.GetFullPath(temp).Length>=260)throw new PathTooLongException("Journal-/Antwortpfad zu lang; kuerzeren Laufzeitordner konfigurieren.");
        try {
            using(var fs=new FileStream(temp,FileMode.CreateNew,FileAccess.Write,FileShare.None)) {
                using(var writer=XmlWriter.Create(fs,new XmlWriterSettings {Encoding=new UTF8Encoding(false,true),Indent=false,NewLineHandling=NewLineHandling.Entitize,CloseOutput=false})) doc.Save(writer);
                fs.Flush(true);
            }
            if(File.Exists(path)) File.Replace(temp,path,null); else File.Move(temp,path);
        } finally {if(File.Exists(temp))File.Delete(temp);}
    }
    // VERBATIM (53-57)
    public static XmlDocument LoadXml(string path) {
        var d=new XmlDocument(); d.XmlResolver=null;d.PreserveWhitespace=true;
        using(var r=XmlReader.Create(path,new XmlReaderSettings {DtdProcessing=DtdProcessing.Prohibit,XmlResolver=null,MaxCharactersInDocument=8*1024*1024})) d.Load(r);
        return d;
    }
    // VERBATIM (61-81)
    public static void ValidateValue(string value,string label) {
        if(value==null || value.IndexOf('�')>=0 || (value.Length>0&&String.IsNullOrWhiteSpace(value)))throw new Exception("Ungueltiger oder unklarer Textwert: "+label);
        XmlConvert.VerifyXmlChars(value);
    }
    public static string EncodeOldValue(string value) {
        var bytes=new byte[value.Length*2];for(int i=0;i<value.Length;i++){bytes[2*i]=(byte)value[i];bytes[2*i+1]=(byte)(value[i]>>8);}return Convert.ToBase64String(bytes);
    }
    public static void WriteScalar(XmlElement node,string value) {
        node.RemoveAttribute("encoding");bool strict=true;try{ValidateValue(value,"scalar");}catch{strict=false;}
        if(strict)node.InnerText=value;else{node.SetAttribute("encoding","base64-utf16le");node.InnerText=EncodeOldValue(value);}
    }
    // VERBATIM (88-99)
    public static bool TryClaim(string source,string claimed) {
        try {File.Move(source,claimed);return true;}
        catch(FileNotFoundException) {return false;}
    }
    public static void CheckEnvelope(XmlElement c,string token,string key,string path) {
        DateTime expires;
        if(c.Name!="command" || c.GetAttribute("session")!=token || c.GetAttribute("projectKey")!=key ||
           c.GetAttribute("projectName")!=AllowedName || c.GetAttribute("projectType")!=AllowedProjectType ||
           !String.Equals(c.GetAttribute("projectPath"),path,AllowedProjectType=="DesktopCloud"?StringComparison.Ordinal:StringComparison.OrdinalIgnoreCase)) throw new Exception("IDENTITAET: Sitzung oder Projekt stimmt nicht.");
        if(!DateTime.TryParse(c.GetAttribute("expiresUtc"),null,System.Globalization.DateTimeStyles.RoundtripKind,out expires) ||
           expires.Kind!=DateTimeKind.Utc || expires<=DateTime.UtcNow || expires>DateTime.UtcNow.AddMinutes(3)) throw new Exception("ABGELAUFEN: Auftrag ist nicht mehr gueltig.");
    }
    // VERBATIM (203-205)
    static bool HasPriorArtifacts(string session,string id) {
        return new[]{".claimed.xml",".response.xml",".journal.xml",".import.xml",".categories.xml",".snapshot.xml"}.Any(s=>File.Exists(Path.Combine(session,id+s)));
    }

    // Port of ProcessRequestCoreAsync (253-311) for read operations only.
    public static bool Process(string path,string session,string token,string key,string projectPath) {
        string requestId=Path.GetFileName(path).Replace(".request.xml","");Guid parsed;
        if(!Guid.TryParseExact(requestId,"N",out parsed))return false;
        if(!String.Equals(Path.GetFullPath(path),Path.GetFullPath(Path.Combine(session,requestId+".request.xml")),StringComparison.OrdinalIgnoreCase))throw new Exception("Auftrag liegt ausserhalb der gebundenen Sitzung.");
        if(Mode=="force-duplicate") File.WriteAllText(Path.Combine(session,requestId+".journal.xml"),"<journal/>");
        if(HasPriorArtifacts(session,requestId)) {
            string quarantine=Path.Combine(session,requestId+".duplicate."+Guid.NewGuid().ToString("N")+".xml");
            if(TryClaim(path,quarantine)) {
                var rejected=new XmlDocument();rejected.LoadXml("<result/>");var duplicate=rejected.DocumentElement;
                duplicate.SetAttribute("ok","false");duplicate.SetAttribute("outcome","not-executed-duplicate");duplicate.SetAttribute("requestId",requestId);duplicate.SetAttribute("session",token);duplicate.SetAttribute("projectKey",key);duplicate.SetAttribute("projectPath",projectPath);duplicate.SetAttribute("quarantine",quarantine);
                string attempt="";try{attempt=LoadXml(quarantine).DocumentElement.GetAttribute("attemptId");}catch{}
                Guid attemptGuid;if(!Guid.TryParseExact(attempt,"N",out attemptGuid))attempt=Guid.NewGuid().ToString("N");duplicate.SetAttribute("attemptId",attempt);
                string receipt=Path.Combine(session,attempt+".duplicate-result.xml");if(!File.Exists(receipt))AtomicSave(rejected,receipt);
            }
            return false;
        }
        string claimed=Path.Combine(session,requestId+".claimed.xml");if(!TryClaim(path,claimed))return false;
        if(Mode=="late") System.Threading.Thread.Sleep(2500);
        var reply=new XmlDocument();reply.LoadXml("<result/>");var result=reply.DocumentElement;
        result.SetAttribute("requestId",requestId);result.SetAttribute("session",token);result.SetAttribute("projectKey",key);result.SetAttribute("projectPath",projectPath);
        try {
            var c=LoadXml(claimed).DocumentElement;string attempt=c.GetAttribute("attemptId");
            if(attempt!=""){Guid attemptGuid;if(!Guid.TryParseExact(attempt,"N",out attemptGuid))throw new Exception("Ungueltige Versuchs-ID.");result.SetAttribute("attemptId",attempt);}
            CheckEnvelope(c,token,key,projectPath);
            if(c.GetAttribute("requestId")!=requestId)throw new Exception("Auftrags-ID stimmt nicht.");
            string op=c.GetAttribute("operation");
            bool cloud=AllowedProjectType=="DesktopCloud";
            if(cloud){result.SetAttribute("readScope","cloud-sdk-cache");result.SetAttribute("remoteVerified","false");}
            if(op=="status"){result.SetAttribute("name",AllowedName);result.SetAttribute("type",AllowedProjectType);result.SetAttribute("total","2");result.SetAttribute("writes",false.ToString());result.SetAttribute("dirty",false.ToString());}
            else if(op=="list"){
                int offset=Int32.Parse(c.GetAttribute("offset")),limit=Int32.Parse(c.GetAttribute("limit"));
                if(offset<0||limit<1||limit>200)throw new Exception("Ungueltige Seitengroesse.");
                result.SetAttribute("total","2");
                var titles=new[]{"Plain title\r\nwith CRLF", Mode=="bad-title"?"Imported \u0001 control":"Second"};
                for(int i=0;i<titles.Length;i++){if(i<offset||i>=offset+limit)continue;var item=reply.CreateElement("reference");item.SetAttribute("id","18000000-0000-0000-0000-00000000000"+(i+1));WriteScalar(item,titles[i]);result.AppendChild(item);}
            }
            else if(op=="get-field"){
                if(c.GetAttribute("id")!="18000000-0000-0000-0000-000000000001")throw new Exception("Titel-ID nicht im gebundenen Projekt: "+c.GetAttribute("id"));
                WriteScalar(result, Mode=="damaged"?"x\uD800y":(Mode=="space"?" ":"a\r\nb\rc"));
            }
            else if(op=="snapshot"){
                string dest=Path.Combine(session,requestId+".snapshot.xml");
                var s=new XmlDocument();s.LoadXml("<CitaviExchangeData><References><Reference id=\"18000000-0000-0000-0000-000000000001\"><Title>Synthetic work</Title><Year>2020</Year></Reference></References></CitaviExchangeData>");
                s.DocumentElement.SetAttribute("ConnectionIdentifier",cloud?projectPath.Substring(6):projectPath);
                s.Save(dest);result.SetAttribute("file",dest);
            }
            else throw new Exception("Befehl nicht freigegeben: "+op);
            result.SetAttribute("ok","true");
        }catch(Exception ex){result.SetAttribute("ok","false");result.AppendChild(reply.CreateElement("error")).InnerText=ex.GetBaseException().Message;}
        AtomicSave(reply,Path.Combine(session,requestId+".response.xml"));return true;
    }

    // Port of the timer loop (348-358): an exception stops the bridge (state=closed).
    public static string Loop(string session,string token,string key,string projectPath,string stopFile,int seconds) {
        var end=DateTime.UtcNow.AddSeconds(seconds);
        try {
            while(!File.Exists(stopFile)&&DateTime.UtcNow<end){
                foreach(string path in Directory.GetFiles(session,"*.request.xml").OrderBy(x=>x)) Process(path,session,token,key,projectPath);
                System.Threading.Thread.Sleep(50);
            }
            return "stopped-normally";
        } catch(Exception ex) { return "BRIDGE-STOPPED: "+ex.GetType().Name+": "+ex.Message; }
    }
}
