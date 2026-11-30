package vexriscv.demo

import spinal.core._
import vexriscv._
import vexriscv.plugin._

// The external write-back cache must acknowledge a fence before DMA.
class I9FencePlugin extends Plugin[VexRiscv] {
  private object MemoryFence extends Stageable(Bool)
  private object InstructionFence extends Stageable(Bool)

  override def setup(cpu: VexRiscv): Unit = {
    val decoder = cpu.service(classOf[DecoderService])
    decoder.addDefault(MemoryFence, False)
    decoder.addDefault(InstructionFence, False)
    decoder.add(Riscv.FENCE, List(MemoryFence -> True))
    decoder.add(Riscv.FENCE_I, List(MemoryFence -> True, InstructionFence -> True))
  }

  override def build(cpu: VexRiscv): Unit = {
    val fenceRequest = out Bool()
    val fenceDone = in Bool()
    val invalidate = out Bool()
    val retired = out Bool()
    val stage = cpu.memory
    fenceRequest := stage.arbitration.isValid && stage.input(MemoryFence)
    invalidate := stage.arbitration.isFiring && stage.input(InstructionFence)
    retired := cpu.stages.last.arbitration.isFiring
    stage.arbitration.haltItself setWhen(fenceRequest && !fenceDone)

    fenceRequest.setName("fenceRequest")
    fenceDone.setName("fenceDone")
    invalidate.setName("invalidate")
    retired.setName("retired")
  }
}

object GenI9 extends App {
  SpinalVerilog(new VexRiscv(VexRiscvConfig(plugins = List(
    new IBusSimplePlugin(
      resetVector = 0x200,
      cmdForkOnSecondStage = false,
      cmdForkPersistence = false,
      prediction = DYNAMIC_TARGET,
      historyRamSizeLog2 = 8,
      catchAccessFault = true,
      compressedGen = false
    ),
    new DBusSimplePlugin(
      catchAddressMisaligned = true,
      catchAccessFault = true,
      earlyInjection = true
    ),
    new DecoderSimplePlugin(catchIllegalInstruction = true),
    new RegFilePlugin(regFileReadyKind = plugin.SYNC, zeroBoot = false),
    new IntAluPlugin,
    new SrcPlugin(separatedAddSub = false, executeInsertion = true),
    new FullBarrelShifterPlugin,
    new HazardSimplePlugin(
      bypassExecute = true,
      bypassMemory = true,
      bypassWriteBack = true,
      bypassWriteBackBuffer = true,
      pessimisticUseSrc = false,
      pessimisticWriteRegFile = false,
      pessimisticAddressMatch = false
    ),
    new MulPlugin,
    new DivPlugin,
    new CsrPlugin(CsrPluginConfig.small),
    new BranchPlugin(earlyBranch = false, catchAddressMisaligned = true),
    new I9FencePlugin
  ))))
}
