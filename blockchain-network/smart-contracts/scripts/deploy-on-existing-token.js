// Deploy Organization, ServiceManager and TaskManager on top of an EXISTING IE Coin
// (e.g. OP Sepolia, IERoboticsAILab/iecoin#1). No token is minted or handed out:
// every wallet keeps its IEC. Used to move RODEO to new contracts (v2.1, 2026-12).
//
//   IECOIN_ADDRESS=0x...   the token to keep (required)
//   ORACLE_ADDRESS=0x...   the oracle's wallet (required)
//   LOGISTICS_TIMEOUT_S    execution limit for Logistics tasks (default 900)
//   DEPOSIT_IEC            IEC to move from the owner wallet into the new Organization (default 0)
//   PRIVATE_KEY_ORGANIZATION  the organization owner's key (org-web's wallet): it owns the
//                          new Organization, as it owned the old one
//
//   npx hardhat run --network opsepolia scripts/deploy-on-existing-token.js
import hardhat from "hardhat";
import fs from "node:fs";
import path from "node:path";

const { ethers, network } = hardhat;

function need(name) {
  const v = process.env[name];
  if (!v || !ethers.isAddress(v)) throw new Error(`set ${name} to an address`);
  return ethers.getAddress(v);
}

async function main() {
  const tokenAddr = need("IECOIN_ADDRESS");
  const oracleAddr = need("ORACLE_ADDRESS");
  const timeout = Number(process.env.LOGISTICS_TIMEOUT_S || 900);
  const deposit = ethers.parseEther(String(process.env.DEPOSIT_IEC || "0"));
  const signers = await ethers.getSigners();
  // the organization owner: the only key on OP Sepolia, the second one on Ganache
  const owner = network.name === "opsepolia" ? signers[0] : signers[1];

  const token = await ethers.getContractAt("contracts/IECoin.sol:IECoin", tokenAddr);
  console.log(`network ${network.name}, owner ${owner.address}`);
  console.log(`token   ${tokenAddr} (${await token.symbol()}), owner holds ${ethers.formatEther(await token.balanceOf(owner.address))}`);
  if (deposit > 0n && (await token.balanceOf(owner.address)) < deposit) {
    throw new Error(`DEPOSIT_IEC ${ethers.formatEther(deposit)} is more than the owner holds`);
  }

  const org = await (await ethers.getContractFactory("contracts/Organization.sol:Organization"))
    .connect(owner).deploy(tokenAddr);
  await org.waitForDeployment();
  const sm = await (await ethers.getContractFactory("contracts/ServiceManager.sol:ServiceManager"))
    .connect(owner).deploy(org.target);
  await sm.waitForDeployment();
  const tm = await (await ethers.getContractFactory("contracts/TaskManager.sol:TaskManager"))
    .connect(owner).deploy(tokenAddr, org.target);
  await tm.waitForDeployment();

  await (await org.connect(owner).setServiceManager(sm.target)).wait();
  await (await org.connect(owner).setTaskManager(tm.target)).wait();
  await (await org.connect(owner).setOracle(oracleAddr)).wait();
  await (await org.connect(owner).setTaskTimeout("Logistics", timeout)).wait();
  if (deposit > 0n) {
    await (await token.connect(owner).approve(org.target, deposit)).wait();
    await (await org.connect(owner).deposit(deposit)).wait();
  }

  // read back what the contracts now say
  if ((await tm.oracle()) !== oracleAddr) throw new Error("oracle not set");
  if ((await org.taskManager()) !== tm.target || (await org.serviceManager()) !== sm.target) {
    throw new Error("Organization not wired to the new managers");
  }
  const block = await ethers.provider.getBlockNumber();
  const out = {
    chainId: Number((await ethers.provider.getNetwork()).chainId),
    network: network.name,
    timestamp: new Date().toISOString(),
    startBlock: block,
    contracts: {
      IECoin: { address: tokenAddr },
      Organization: { address: org.target },
      ServiceManager: { address: sm.target },
      TaskManager: { address: tm.target },
    },
    oracle: oracleAddr,
    logisticsTimeoutS: timeout,
  };
  const dir = path.join(process.cwd(), "deployments");
  fs.mkdirSync(dir, { recursive: true });
  const file = path.join(dir, `${out.chainId}-${network.name}.json`);
  fs.writeFileSync(file, JSON.stringify(out, null, 2));

  console.log(`\nOrganization    ${org.target}`);
  console.log(`ServiceManager  ${sm.target}`);
  console.log(`TaskManager     ${tm.target}`);
  console.log(`oracle          ${oracleAddr}; Logistics limit ${timeout} s`);
  console.log(`Organization holds ${ethers.formatEther(await token.balanceOf(org.target))} IEC`);
  console.log(`deployed at block ${block} (start the bridge and oracle from here); saved ${file}`);
}

main().catch((e) => {
  console.error("deployment failed:", e.message || e);
  process.exitCode = 1;
});
