import ghidra.app.script.GhidraScript;
import ghidra.program.model.mem.*;
import java.io.*;
public class AddBlob1 extends GhidraScript {
  public void run() throws Exception {
    String path = getScriptArgs()[0];
    File f = new File(path);
    try (InputStream in = new FileInputStream(f)) {
      MemoryBlock b = currentProgram.getMemory().createInitializedBlock(
        "itcm_blob1", toAddr(0), in, f.length(), monitor, false);
      b.setRead(true); b.setWrite(false); b.setExecute(true);
    }
    // vector table: reset handler
    long reset = getInt(toAddr(4)) & 0xffffffffL;
    createFunction(toAddr(reset & ~1L), "Reset_Handler");
    addEntryPoint(toAddr(reset & ~1L));
    println("blob1 added, reset=" + Long.toHexString(reset));
  }
}
