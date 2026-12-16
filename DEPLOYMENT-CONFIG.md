# RODEO Smart Contract Configuration Guide

After deploying new smart contracts, you need to update the addresses in multiple components. This guide shows where to update them.

## 1. Finding Your Deployed Addresses

After running the Hardhat deployment:

```bash
cd blockchain-network/smart-contracts
cat deployments/1337.json
```

This file contains all deployed contract addresses for chain ID 1337 (local Ganache).

## 2. Update Oracle Configuration

**Location**: `oracle/docker/.env`

```bash
cd oracle/docker
nano .env
```

Update these values:
```bash
ORGANIZATION_ADDRESS=0x...
TASK_MANAGER_ADDRESS=0x...
SERVICE_MANAGER_ADDRESS=0x...
IECOIN_ADDRESS=0x...

ORACLE_ADDRESS=0x...
ORACLE_PRIVATE_KEY=0x...
```

Restart:
```bash
docker compose restart
# or
./oracle-docker.sh restart
```

**📖 Detailed guide**: [oracle/docker/CONFIG-UPDATE.md](oracle/docker/CONFIG-UPDATE.md)

## 3. Update Org-Web Configuration

**Location**: `dao-bridge/org-web/.env`

```bash
cd dao-bridge/org-web
nano .env
```

Update these values:
```bash
ORGANIZATION_ADDRESS=0x...
TASK_MANAGER_ADDRESS=0x...
SERVICE_MANAGER_ADDRESS=0x...
IECOIN_ADDRESS=0x...

# Organization wallet
ORGANIZATION_ADDRESS_WALLET=0x...
ORGANIZATION_PRIVATE_KEY=0x...
```

Restart:
```bash
docker compose restart
```

**📖 Detailed guide**: `dao-bridge/org-web/.env` (has inline comments)

## 4. Update ROS-Ethereum Bridge Configuration

**Location**: `dao-bridge/ros2-eth-bridge/docker/configs/dao.yaml`

```bash
cd dao-bridge/ros2-eth-bridge/docker/configs
nano dao.yaml
```

Update the `contracts` section:
```yaml
contracts:
  iecoin: "0x..."
  organization: "0x..."
  task_manager: "0x..."
  service_manager: "0x..."
```

The wallet section names the robot's address and keystore (created with
`dao-bridge/ros2-eth-bridge/scripts/make_wallet.py`):
```yaml
wallet:
  keystore_path: ~/.ros_eth/wallet.json
  address: "15d34AAf54267DB7D7c367839AAf71A00a2C6A65"
```

Restart:
```bash
cd ..
docker compose restart
```

**📖 Detailed guide**: [dao-bridge/ros2-eth-bridge/README.md](dao-bridge/ros2-eth-bridge/README.md)

## 5. Robot scripts

Robots never hold contract addresses themselves: they call the bridge's actions
and services, and the bridge reads `dao.yaml`. The demo in
`quick-start/` needs no update.

## IE Coin on OP Sepolia

The lab's IE Coin runs on **OP Sepolia** (chain id `11155420`, RPC
`https://optimism-sepolia-rpc.publicnode.com`; `sepolia.optimism.io` rate-limits
the whole stack per IP), explorer https://sepolia-optimism.etherscan.io,
lab explorer https://iecoin.cyphy.life); see IERoboticsAILab/iecoin#1.

RODEO's contracts there are **v2.1**, deployed on 2026-12-16 at block 52812091 by the
operator `0xdB3E…0146`:

| Contract | Address |
|---|---|
| IE Coin (UUPS proxy, kept) | `0x0235a0145303B013561FD1E9658F8eD8BA5629Bd` |
| Organization | `0x0f0Fc74cDEcFb19217f49725292C95Fe1A9F8cC5` |
| ServiceManager | `0x1cdFA5fE1fd174292c885Aadfc18231eb1fb14D3` |
| TaskManager | `0xf8015ed59e96C1d6e6278e4Bcd1E91E00DE7a1e3` |

The oracle is `0xE384…Ac4e`, and Logistics tasks have an on-chain limit of 900 s. The
Organization was funded with 10,000 IEC.

Retired (2026-11-18 to 12-16, history only): Organization `0xA012…d426`, ServiceManager
`0x0C3C…87CA` and TaskManager `0xddB7…4978`. They predate the on-chain time limits, and
finished task 10 blocked their payments (see below).

The local Ganache settings stay the default; OP Sepolia is chosen per component:

| Component | OP Sepolia settings | Key |
|---|---|---|
| org-web | `dao-bridge/org-web/.env.opsepolia` (from `.env.opsepolia.example`) | operator (Organization owner) `0xdB3E…0146` |
| oracle | `oracle/docker/.env.opsepolia` (from `.env.opsepolia.example`) | oracle `0xE384…Ac4e` |
| bridge | `dao-bridge/ros2-eth-bridge/docker/configs/dao.opsepolia.yaml` | robot `0xf31e…917f`, keystore `~/.ros_eth/wallet_opsepolia.json` |

The keys are in Bitwarden (CyPhy Life → Lab Infra, "RODEO Sepolia wallets +
contracts"). The `.env.opsepolia` files are gitignored; never put these keys in a
tracked file.

Once:

```bash
cd ~/rodeo-ros2
# robot keystore (Enter = empty passphrase); the key is read without echo
read -rs -p "robot private key: " ROBOT_PRIVATE_KEY; echo; export ROBOT_PRIVATE_KEY
python3 dao-bridge/ros2-eth-bridge/scripts/make_wallet.py --out ~/.ros_eth/wallet_opsepolia.json
unset ROBOT_PRIVATE_KEY
cp dao-bridge/org-web/.env.opsepolia.example dao-bridge/org-web/.env.opsepolia   # add the operator key
cp oracle/docker/.env.opsepolia.example oracle/docker/.env.opsepolia             # add the oracle key
```

Start (Ganache not needed):

```bash
cd ~/rodeo-ros2/oracle/docker && docker compose --env-file .env.opsepolia up -d --force-recreate
cd ~/rodeo-ros2/dao-bridge/org-web && docker compose --env-file .env.opsepolia up -d --force-recreate
cd ~/rodeo-ros2/dao-bridge/ros2-eth-bridge/docker
DAO_CONFIG=dao.opsepolia.yaml WALLET_PATH=~/.ros_eth/wallet_opsepolia.json ETH_POLL_INTERVAL_SEC=5 \
ROS_DOMAIN_ID=41 ROBOT_NAMESPACE=panther RMW_IMPLEMENTATION=rmw_cyclonedds_cpp docker compose up -d --force-recreate
cd ~/rodeo-ros2/quick-start/docker
RODEO_WALLET=0xF31E405a68CAa3f021027395d7A7D2F6987d917f \
ROS_DOMAIN_ID=41 ROBOT_NAMESPACE=panther RMW_IMPLEMENTATION=rmw_cyclonedds_cpp docker compose up -d --no-deps --force-recreate agent
```

Check: the bridge logs `chain 11155420`; the agent registers its service (first
time on the new contracts); org-web's catalog lists it with the 15 min limit and
the org-web log says `task timer: limits {'Logistics': 900}`. Deposit IEC into the
Organization (org-web, organization box) before posting tasks from it. Back to
Ganache: the same commands without `--env-file`, `DAO_CONFIG`, `WALLET_PATH`,
`ETH_POLL_INTERVAL_SEC` and `RODEO_WALLET`.

## Moving OP Sepolia to the v2.1 contracts

### Why

The first OP Sepolia contracts (Organization `0xA012…d426`, TaskManager `0xddB7…4978`,
ServiceManager `0x0C3C…87CA`) could re-activate a task that had already been verified.

On 2026-12-11 task 10 was re-activated after it was verified. From then on:
- every approval tried to assign task 10 to the freed robot;
- the assignment reverted with "Already assigned", and the approval reverted with it;
- the robot delivered and was never paid. Task 12's approval failed this way.

Task 10 can't be removed, unassigned or deactivated on those contracts.

### What v2.1 changes

- Finished tasks can't be re-activated.
- Matching only looks at tasks that are waiting for an executor.
- A failed follow-on assignment can no longer undo the verdict or the unassignment that triggered it.
- A verdict needs a submitted proof.
- The Organization has an owner-only `withdraw`.
- On-chain time limits are included. org-web and the oracle detect them and switch on their own.

### What stays and what is new

- **Kept:** the IE Coin and every wallet's balance.
- **New:** the Organization, ServiceManager and TaskManager, deployed by the same owner wallet. Task numbers start again at 1.
- **History:** the old contracts stay on chain and their tasks stay readable on the explorer.
- **Stranded:** the IEC left in the old Organization (8,800) and in the old TaskManager's escrow (800). The old contracts have no way to release them.

### Steps

Run them in a quiet window, with no task running.

1. **Deploy**, on a machine with this repo and Docker. The owner key is org-web's operator key, read from the prompt without echo:
   ```bash
   cd ~/rodeo-ros2/blockchain-network/smart-contracts
   docker build -q -f docker/Dockerfile -t rodeo-deployer .
   read -rs -p "organization owner key: " K; echo
   docker run --rm -e PRIVATE_KEY_ORGANIZATION="$K" \
     -e IECOIN_ADDRESS=0x0235a0145303B013561FD1E9658F8eD8BA5629Bd \
     -e ORACLE_ADDRESS=0xE38432ea907059d785954F17458722618B84Ac4e \
     -e LOGISTICS_TIMEOUT_S=900 -e DEPOSIT_IEC=0 \
     -v "$PWD/deployments:/app/deployments" --entrypoint sh rodeo-deployer \
     -c 'npx hardhat run --network opsepolia scripts/deploy-on-existing-token.js'
   unset K
   ```
   It prints the three new addresses and the block it deployed at. It also saves them to `deployments/11155420-opsepolia.json`.
2. **Fund the new Organization.** In org-web's organization box, deposit IEC from the owner wallet, or set `DEPOSIT_IEC` in step 1.
3. **Put the new addresses everywhere:**
   - `deploy/portainer-stack.yml`: `ORGANIZATION_ADDRESS`, `TASK_MANAGER_ADDRESS`, `SERVICE_MANAGER_ADDRESS`, and `START_BLOCK` = the deploy block. Pushing to `main` deploys org-web and the oracle on colossus.
   - `dao-bridge/ros2-eth-bridge/docker/configs/dao.opsepolia.yaml`: `organization`, `task_manager`, `service_manager`.
   - `dao-bridge/org-web/.env.opsepolia.example` and `oracle/docker/.env.opsepolia.example`.
4. **Robots:** release a tag, e.g. `v2.1.0`, and point each robot's `RODEO_REF` at it. The bridge's checkpoint can stay. Its agent registers its services on the new contracts when it restarts.
5. **Check:**
   - one delivery all the way to payment;
   - a rejected task that is re-activated runs again;
   - org-web shows no "Activate" on executed tasks;
   - the oracle logs `Approved task N (block …)`.
6. **Record:** in the table above, replace the old addresses with the new ones, and keep the old ones in a line below it for the explorer.

## Quick Update Script

`scripts/update-addresses.sh` updates the oracle, org-web and bridge configs in
one go (it installs `jq` if missing):

```bash
./scripts/update-addresses.sh blockchain-network/smart-contracts/deployments/1337.json
```

Then restart the containers:

```bash
cd oracle/docker && docker compose restart
cd ../../dao-bridge/org-web && docker compose restart
cd ../ros2-eth-bridge/docker && docker compose restart
```

## Configuration Priority

Each component follows this priority order:

### Oracle
1. Environment variables (`.env` file) ⭐ **RECOMMENDED**
2. `addresses.json` file (fallback)

### Org-Web
1. Environment variables (`.env` file) ⭐ **RECOMMENDED**
2. `backend/addresses.json` file (fallback)

### ROS-Ethereum Bridge
1. `configs/dao.yaml` file ⭐ **ONLY OPTION**

## Verification

After updating, verify each component:

### Oracle
```bash
docker logs rodeo-oracle --tail 20
# Look for: "✅ Oracle configuration loaded from environment variables"
```

### Org-Web
```bash
docker logs org-web-console --tail 20
# Look for: "✅ Configuration loaded via environment variables"
```

### ROS-Ethereum Bridge
```bash
docker logs ros2-eth-bridge --tail 50
# Look for: "dao_listener ready — chain 1337"
# Look for: "dao_writer ready — chain 1337"
```

## Troubleshooting

**Problem**: Services start but can't interact with contracts

**Solution**: Verify addresses match deployment:
```bash
# Check what each service is using
docker logs rodeo-oracle | grep -i address
docker logs org-web-console | grep -i address
docker logs ros2-eth-bridge | grep -i ready

# Compare with deployment
cat blockchain-network/smart-contracts/deployments/1337.json
```

**Problem**: "Contract not deployed" errors

**Solution**: Ensure blockchain is running and contracts are deployed at the specified addresses

**Problem**: Transaction failures

**Solution**: Check that wallet addresses have sufficient ETH balance
