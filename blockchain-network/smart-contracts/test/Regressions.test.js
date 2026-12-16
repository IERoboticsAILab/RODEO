// What went wrong on OP Sepolia with the Panther (2026-12-11 to 12-16), on the real
// contracts: a verified task was re-activated, after which every approval reverted with
// "Already assigned"; the robot delivered but was never paid.
import { expect } from "chai";
import hre from "hardhat";

const { ethers } = hre;
const IEC = (n) => ethers.parseEther(String(n));
const S = { Unassigned: 0n, Assigned: 1n, Executed: 2n };

describe("Regressions (Panther, 2026-12)", function () {
  let owner, robot, oracle, outsider, iec, org, sm, tm;

  beforeEach(async function () {
    [owner, robot, oracle, outsider] = await ethers.getSigners();
    iec = await (await ethers.getContractFactory("contracts/IECoin.sol:IECoin")).deploy(IEC(100000), owner.address);
    org = await (await ethers.getContractFactory("Organization")).deploy(await iec.getAddress());
    sm = await (await ethers.getContractFactory("ServiceManager")).deploy(await org.getAddress());
    tm = await (await ethers.getContractFactory("TaskManager")).deploy(await iec.getAddress(), await org.getAddress());
    await org.setServiceManager(await sm.getAddress());
    await org.setTaskManager(await tm.getAddress());
    await org.setOracle(oracle.address);
    await iec.approve(await org.getAddress(), IEC(5000));
    await org.deposit(IEC(5000));
    // the Panther's delivery service, 100 IEC
    await sm.connect(robot).registerService("Delivery", "{}", "Logistics", "ItemTransport", IEC(100), 0);
  });

  const post = async () => {
    await org.registerTask("{}", "Logistics", "ItemTransport", IEC(100));
    return Number(await tm.getTotalTasks());
  };
  const deliver = async (id) => tm.connect(robot).submitProof(id, "file:///proof#sha256=00");
  const status = async (id) => (await tm.getTask(id)).status;

  it("a verified task can't be re-activated (task 10)", async function () {
    const t = await post();
    await deliver(t);
    await tm.connect(oracle).oracleFulfill(t, true, "");
    expect(await status(t)).to.equal(S.Executed);
    await expect(org.activateTask(t)).to.be.revertedWith("Task is assigned or already executed");
    expect(await tm.isAssignable(t)).to.equal(false);
  });

  it("approvals pay and hand the robot the next waiting task (task 12)", async function () {
    const first = await post();          // assigned to the robot at once
    const second = await post();         // waits: the robot is busy
    expect(await status(first)).to.equal(S.Assigned);
    expect(await status(second)).to.equal(S.Unassigned);

    await deliver(first);
    const before = await iec.balanceOf(robot.address);
    await expect(tm.connect(oracle).oracleFulfill(first, true, ""))
      .to.emit(tm, "TaskVerified").withArgs(first)
      .and.to.emit(tm, "TaskAssigned").withArgs(second);
    expect(await iec.balanceOf(robot.address) - before).to.equal(IEC(100));
    expect(await status(first)).to.equal(S.Executed);
    expect(await status(second)).to.equal(S.Assigned);
  });

  it("TaskRewardPaid is emitted once per approval", async function () {
    const t = await post();
    await deliver(t);
    const rc = await (await tm.connect(oracle).oracleFulfill(t, true, "")).wait();
    const paid = rc.logs.filter((l) => l.fragment && l.fragment.name === "TaskRewardPaid");
    expect(paid.length).to.equal(1);
  });

  it("a rejected task re-activated by its creator is assigned and paid again (tasks 8, 9)", async function () {
    const t = await post();
    await deliver(t);
    await expect(tm.connect(oracle).oracleFulfill(t, false, "package weight changed in transit"))
      .to.emit(tm, "TaskRejected");
    expect(await status(t)).to.equal(S.Unassigned);

    await iec.approve(await org.getAddress(), IEC(100));
    await org.deposit(IEC(100));
    await org.activateTask(t);
    expect(await status(t)).to.equal(S.Assigned);
    expect((await tm.getTask(t)).executor).to.equal(robot.address);
    await deliver(t);
    await tm.connect(oracle).oracleFulfill(t, true, "");
    expect(await status(t)).to.equal(S.Executed);
  });

  it("unassigning a task frees the robot for the next one", async function () {
    const first = await post();
    const second = await post();
    await deliver(first);                       // proof in, oracle hasn't answered yet
    await expect(org.unassignTask(first)).to.emit(tm, "TaskAssigned").withArgs(second);
    expect(await status(first)).to.equal(S.Unassigned);
    expect(await status(second)).to.equal(S.Assigned);
  });

  it("finished tasks never block matching, however many there are", async function () {
    for (let i = 0; i < 3; i++) {
      const t = await post();
      await deliver(t);
      await tm.connect(oracle).oracleFulfill(t, true, "");
    }
    const next = await post();
    expect(await status(next)).to.equal(S.Assigned);
    await deliver(next);
    await tm.connect(oracle).oracleFulfill(next, true, "");
    expect(await status(next)).to.equal(S.Executed);
  });

  it("a verdict needs a submitted proof", async function () {
    const t = await post();
    await expect(tm.connect(oracle).oracleFulfill(t, true, "")).to.be.revertedWith("No proof submitted");
    await expect(tm.connect(oracle).oracleFulfill(t, false, "x")).to.be.revertedWith("No proof submitted");
  });

  it("the owner can withdraw the organization's funds; nobody else can", async function () {
    const orgAddr = await org.getAddress();
    const held = await iec.balanceOf(orgAddr);
    await expect(org.connect(outsider).withdraw(outsider.address, 1))
      .to.be.revertedWithCustomError(org, "OwnableUnauthorizedAccount");
    await expect(org.withdraw(outsider.address, held)).to.emit(org, "Withdrawn").withArgs(outsider.address, held);
    expect(await iec.balanceOf(orgAddr)).to.equal(0n);
  });

  it("deposit adds to the TaskManager's allowance instead of replacing it", async function () {
    const orgAddr = await org.getAddress();
    const tmAddr = await tm.getAddress();
    const before = await iec.allowance(orgAddr, tmAddr);
    await iec.approve(orgAddr, IEC(1));
    await org.deposit(IEC(1));
    expect(await iec.allowance(orgAddr, tmAddr)).to.equal(before + IEC(1));
  });
});
