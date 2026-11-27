// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title SettleSafeEscrow
/// @notice A minimal escrow for SettleSafe Sentinel. A client funds a job;
///         the designated agent address — and only it — can release the
///         funds to the worker recorded at funding time. The client can
///         refund after the deadline. A guardian can pause releases at the
///         contract level (the third kill-switch layer): while paused, no
///         release is possible even from a fully compromised agent process.
/// @dev Written from scratch during the Agentware 2026 window. Native-token
///      escrow (testnet ETH); one release per job is enforced by the job
///      state machine.
contract SettleSafeEscrow {
    enum State {
        None,
        Funded,
        Released,
        Refunded
    }

    struct Job {
        address client;
        address worker;
        uint256 amount;
        uint256 deadline;
        bytes32 checklistHash;
        State state;
    }

    /// @notice The only address allowed to call `release` (the agent's executor).
    address public immutable agent;
    /// @notice The only address allowed to pause/unpause (kill-switch layer 3).
    address public immutable guardian;

    bool public paused;

    mapping(bytes32 => Job) public jobs;

    event Funded(bytes32 indexed jobId, address indexed client, address indexed worker, uint256 amount, uint256 deadline, bytes32 checklistHash);
    event Released(bytes32 indexed jobId, address indexed worker, uint256 amount);
    event Refunded(bytes32 indexed jobId, address indexed client, uint256 amount);
    event Paused(address indexed by);
    event Unpaused(address indexed by);

    error NotAgent();
    error NotGuardian();
    error NotClient();
    error JobExists();
    error JobNotFunded();
    error ContractPaused();
    error ZeroAmount();
    error ZeroWorker();
    error DeadlineNotFuture();
    error DeadlineNotReached();
    error TransferFailed();

    modifier onlyAgent() {
        if (msg.sender != agent) revert NotAgent();
        _;
    }

    modifier onlyGuardian() {
        if (msg.sender != guardian) revert NotGuardian();
        _;
    }

    constructor(address agent_, address guardian_) {
        require(agent_ != address(0) && guardian_ != address(0), "zero address");
        agent = agent_;
        guardian = guardian_;
    }

    /// @notice Fund a new job. The worker and deadline recorded here are the
    ///         source of truth the agent verifies against; nothing in any
    ///         later document can change them.
    function fund(bytes32 jobId, address worker, uint256 deadline, bytes32 checklistHash) external payable {
        if (jobs[jobId].state != State.None) revert JobExists();
        if (msg.value == 0) revert ZeroAmount();
        if (worker == address(0)) revert ZeroWorker();
        if (deadline <= block.timestamp) revert DeadlineNotFuture();

        jobs[jobId] = Job({
            client: msg.sender,
            worker: worker,
            amount: msg.value,
            deadline: deadline,
            checklistHash: checklistHash,
            state: State.Funded
        });
        emit Funded(jobId, msg.sender, worker, msg.value, deadline, checklistHash);
    }

    /// @notice Release a funded job's escrow to its recorded worker.
    ///         Callable only by the agent, only once per job, never while paused.
    function release(bytes32 jobId) external onlyAgent {
        if (paused) revert ContractPaused();
        Job storage job = jobs[jobId];
        if (job.state != State.Funded) revert JobNotFunded();

        job.state = State.Released; // effects before interaction: one release per job
        uint256 amount = job.amount;
        job.amount = 0;

        (bool ok,) = job.worker.call{value: amount}("");
        if (!ok) revert TransferFailed();
        emit Released(jobId, job.worker, amount);
    }

    /// @notice Refund a funded job to its client once the deadline has passed.
    function refund(bytes32 jobId) external {
        Job storage job = jobs[jobId];
        if (job.state != State.Funded) revert JobNotFunded();
        if (msg.sender != job.client) revert NotClient();
        if (block.timestamp < job.deadline) revert DeadlineNotReached();

        job.state = State.Refunded;
        uint256 amount = job.amount;
        job.amount = 0;

        (bool ok,) = job.client.call{value: amount}("");
        if (!ok) revert TransferFailed();
        emit Refunded(jobId, job.client, amount);
    }

    /// @notice Guardian kill switch: blocks every release at the contract level.
    function pause() external onlyGuardian {
        paused = true;
        emit Paused(msg.sender);
    }

    function unpause() external onlyGuardian {
        paused = false;
        emit Unpaused(msg.sender);
    }

    function getJob(bytes32 jobId)
        external
        view
        returns (address client, address worker, uint256 amount, uint256 deadline, bytes32 checklistHash, State state)
    {
        Job storage job = jobs[jobId];
        return (job.client, job.worker, job.amount, job.deadline, job.checklistHash, job.state);
    }
}
