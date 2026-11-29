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
  case class Options(output: String = ".", predictorBits: Int = 8,
                     divUnroll: Int = 1, earlyBranch: Boolean = false,
                     earlyShift: Boolean = false, fetchInjector: Boolean = true,
                     predictionBuffer: Boolean = true, compressed: Boolean = false,
                     decodeBranchSrc2: Boolean = false, lateLoad: Boolean = false)

  def readOptions(remaining: List[String], current: Options): Options = remaining match {
    case Nil => current
    case "--output" :: value :: rest => readOptions(rest, current.copy(output = value))
    case "--predictor-bits" :: value :: rest => readOptions(rest, current.copy(predictorBits = value.toInt))
    case "--div-unroll" :: value :: rest => readOptions(rest, current.copy(divUnroll = value.toInt))
    case "--early-branch" :: rest => readOptions(rest, current.copy(earlyBranch = true))
    case "--early-shift" :: rest => readOptions(rest, current.copy(earlyShift = true))
    case "--no-fetch-injector" :: rest => readOptions(rest, current.copy(fetchInjector = false))
    case "--no-prediction-buffer" :: rest => readOptions(rest, current.copy(predictionBuffer = false))
    case "--compressed" :: rest => readOptions(rest, current.copy(compressed = true))
    case "--late-load" :: rest => readOptions(rest, current.copy(lateLoad = true))
    case "--decode-branch-src2" :: rest => readOptions(rest, current.copy(decodeBranchSrc2 = true))
    case flag :: _ => throw new IllegalArgumentException(s"Unknown or incomplete option $flag")
  }

  val options = readOptions(args.toList, Options())
  require(options.predictorBits >= 6 && options.predictorBits <= 11)
  require(Set(1, 2, 4, 8).contains(options.divUnroll))

  val plugins = List(
    new IBusSimplePlugin(
      resetVector = 0x200,
      cmdForkOnSecondStage = false,
      cmdForkPersistence = false,
      prediction = DYNAMIC_TARGET,
      historyRamSizeLog2 = options.predictorBits,
      catchAccessFault = true,
      compressedGen = options.compressed,
      injectorStage = options.fetchInjector,
      predictionBuffer = options.predictionBuffer
    ),
    new DBusSimplePlugin(
      catchAddressMisaligned = true,
      catchAccessFault = true,
      earlyInjection = !options.lateLoad
    ),
    new DecoderSimplePlugin(catchIllegalInstruction = true),
    new RegFilePlugin(regFileReadyKind = if (options.fetchInjector) plugin.SYNC else plugin.ASYNC,
      zeroBoot = false),
    new IntAluPlugin,
    new SrcPlugin(separatedAddSub = false, executeInsertion = true),
    new FullBarrelShifterPlugin(earlyInjection = options.earlyShift),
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
    if (options.divUnroll == 1) new DivPlugin
    else new MulDivIterativePlugin(genMul = false, genDiv = true, divUnrollFactor = options.divUnroll),
    new CsrPlugin(CsrPluginConfig.small),
    new BranchPlugin(earlyBranch = options.earlyBranch, catchAddressMisaligned = true,
      decodeBranchSrc2 = options.decodeBranchSrc2),
    new I9FencePlugin
  )
  SpinalConfig(targetDirectory = options.output).generateVerilog(
    new VexRiscv(VexRiscvConfig(plugins = plugins)))
}
