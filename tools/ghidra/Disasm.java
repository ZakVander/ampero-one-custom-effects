import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.*;
import ghidra.program.model.listing.*;
import ghidra.util.task.ConsoleTaskMonitor;
import java.io.*;
public class Disasm extends GhidraScript {
  public void run() throws Exception {
    String[] a = getScriptArgs();
    PrintWriter out = new PrintWriter(new FileWriter(a[0]));
    Function f = getFunctionAt(toAddr(Long.parseLong(a[1],16)));
    for (Instruction i : currentProgram.getListing().getInstructions(f.getBody(), true))
      if (i.getAddress().getOffset() >= Long.parseLong(a[2],16)) out.println(i.getAddress()+"  "+i);
    Function c = getFunctionAt(toAddr(Long.parseLong(a[3],16)));
    DecompInterface d = new DecompInterface(); d.openProgram(currentProgram);
    DecompileResults r=d.decompileFunction(c,180,new ConsoleTaskMonitor());
    out.println("//==== caller "+c.getName()); out.println(r.getDecompiledFunction().getC());
    out.close();
  }
}
