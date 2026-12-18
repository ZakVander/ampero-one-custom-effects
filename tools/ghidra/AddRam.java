import ghidra.app.script.GhidraScript;
import ghidra.program.model.mem.*;
import java.io.*;
public class AddRam extends GhidraScript {
  void add(String name, long addr, String path) throws Exception {
    Memory m = currentProgram.getMemory();
    if (m.getBlock(name) != null) return;
    File f = new File(path);
    try (InputStream in = new FileInputStream(f)) {
      MemoryBlock b = m.createInitializedBlock(name, toAddr(addr), in, f.length(), monitor, false);
      b.setRead(true); b.setWrite(true); b.setExecute(false);
    }
  }
  void addZero(String name, long addr, long size) throws Exception {
    Memory m = currentProgram.getMemory();
    if (m.getBlock(name) != null) return;
    MemoryBlock b = m.createUninitializedBlock(name, toAddr(addr), size, false);
    b.setRead(true); b.setWrite(true);
  }
  public void run() throws Exception {
    String dir = getScriptArgs()[0];
    add("dtcm_data", 0x20004c00L, dir + "/ram_0x20004c00.bin");
    add("ocram_data", 0x20200000L, dir + "/ram_0x20200000.bin");
    add("sdram_data", 0x81c10000L, dir + "/ram_0x81c10000.bin");
    addZero("dtcm_bss", 0x20009120L, 0x150d4);
    addZero("ocram_bss", 0x202032f8L, 0xc1d4);
    addZero("sdram_bss1", 0x804a2e20L, 0x8049a210L + 0x800030L - 0x804a2e20L);
    addZero("sdram_bss2", 0x81d00000L, 0x177000);
    println("RAM blocks added");
  }
}
