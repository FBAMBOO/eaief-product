using System;
using System.Collections.Generic;
using System.Data;
using System.Globalization;
using System.IO;
using System.Linq;
using Microsoft.Reporting.WinForms;

class BridgeRenderer {
    static int Main(string[] args) {
        try {
            var culture=CultureInfo.InvariantCulture;
            System.Threading.Thread.CurrentThread.CurrentCulture=culture;
            System.Threading.Thread.CurrentThread.CurrentUICulture=culture;
            var detail = new DataTable("TeamRows");
            detail.Columns.Add("Team",typeof(string)); detail.Columns.Add("Item",typeof(string)); detail.Columns.Add("Units",typeof(int));
            var sums = new Dictionary<string,int>();
            foreach(var line in File.ReadAllLines(args[1]).Skip(1)){
                var row=line.Split('\t'); int units=Int32.Parse(row[2],culture);
                detail.Rows.Add(row[0],row[1],units);
                sums[row[0]]=(sums.ContainsKey(row[0])?sums[row[0]]:0)+units;
            }
            var totals=new DataTable("TeamTotals"); totals.Columns.Add("team",typeof(string));totals.Columns.Add("units",typeof(int));
            if(sums.ContainsKey(args[2])) totals.Rows.Add(args[2],sums[args[2]]);
            using(var local=new LocalReport()){
                local.EnableExternalImages=false;local.EnableHyperlinks=false;
                using(var stream=File.OpenRead(args[0]))local.LoadReportDefinition(stream);
                var ds=args[5]=="TeamTotals"?totals:detail;
                local.DataSources.Add(new ReportDataSource(ds.TableName,ds));
                local.SetParameters(new[]{new ReportParameter("Team",args[2])});
                string mime,encoding,extension;string[] streams;Warning[] warnings;
                var bytes=local.Render(args[3],args[3]=="IMAGE"?"<DeviceInfo><OutputFormat>PNG</OutputFormat><DpiX>150</DpiX><DpiY>150</DpiY></DeviceInfo>":null,
                    out mime,out encoding,out extension,out streams,out warnings);
                File.WriteAllBytes(args[4],bytes);
                Console.WriteLine(typeof(LocalReport).Assembly.FullName+" datasource="+ds.TableName+" bound_rows="+ds.Rows.Count+" mime="+mime+" bytes="+bytes.Length+" warnings="+warnings.Length);
                foreach(var warning in warnings)Console.WriteLine(warning.Code+" "+warning.Message);
                return 0;
            }
        }catch(Exception e){
            while(e!=null){Console.Error.WriteLine(e.GetType().Name+": "+e.Message);e=e.InnerException;}
            return 1;
        }
    }
}
