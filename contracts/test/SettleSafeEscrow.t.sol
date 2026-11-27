// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {SettleSafeEscrow} from "../src/SettleSafeEscrow.sol";

// Minimal cheatcode interface so the tests need no external libraries.
interface Vm {
    function prank(address sender) external;
    function deal(address account, uint256 newBalance) external;
    function warp(uint256 newTimestamp) external;
    function expectRevert() external;
}

contract SettleSafeEscrowTest {
    Vm constant vm = Vm(0x7109709ECfa91a80626fF3989D68f67F5b1DD12D);

    address internal agent = address(0xA6E7);
    address internal guardian = address(0x6A2D);
    address internal client = address(0xC11E);
    address internal worker = address(0xBEEF);
    address internal stranger = address(0x57AA);

    SettleSafeEscrow internal escrow;
    bytes32 internal jobId = bytes32("job-001");
    bytes32 internal checklistHash = keccak256("commit+ci+hash");

    function setUp() public {
        escrow = new SettleSafeEscrow(agent, guardian);
        vm.deal(client, 10 ether);
        vm.deal(stranger, 10 ether);
    }

    function _fund() internal {
        vm.prank(client);
        escrow.fund{value: 2 ether}(jobId, worker, block.timestamp + 1 days, checklistHash);
    }

    function assertEq(uint256 a, uint256 b, string memory what) internal pure {
        require(a == b, what);
    }

    function assertTrue(bool c, string memory what) internal pure {
        require(c, what);
    }

    function testFundRecordsJob() public {
        _fund();
        (address c, address w, uint256 amount, uint256 deadline, bytes32 hash, SettleSafeEscrow.State state) =
            escrow.getJob(jobId);
        assertTrue(c == client, "client recorded");
        assertTrue(w == worker, "worker recorded");
        assertEq(amount, 2 ether, "amount recorded");
        assertTrue(deadline > block.timestamp, "deadline in future");
        assertTrue(hash == checklistHash, "checklist hash recorded");
        assertTrue(state == SettleSafeEscrow.State.Funded, "state funded");
    }

    function testReleasePaysWorkerOnce() public {
        _fund();
        uint256 before = worker.balance;
        vm.prank(agent);
        escrow.release(jobId);
        assertEq(worker.balance, before + 2 ether, "worker paid in full");

        // One release per job: a second release must revert.
        vm.prank(agent);
        vm.expectRevert();
        escrow.release(jobId);
    }

    function testReleaseOnlyByAgent() public {
        _fund();
        vm.prank(stranger);
        vm.expectRevert();
        escrow.release(jobId);
    }

    function testPauseBlocksRelease() public {
        _fund();
        vm.prank(guardian);
        escrow.pause();
        vm.prank(agent);
        vm.expectRevert();
        escrow.release(jobId);

        vm.prank(guardian);
        escrow.unpause();
        vm.prank(agent);
        escrow.release(jobId); // works again after a human unpauses
    }

    function testPauseOnlyByGuardian() public {
        vm.prank(stranger);
        vm.expectRevert();
        escrow.pause();
    }

    function testRefundAfterDeadlineToClientOnly() public {
        _fund();
        // Too early: refund must revert.
        vm.prank(client);
        vm.expectRevert();
        escrow.refund(jobId);

        vm.warp(block.timestamp + 2 days);
        // Not the client: must revert.
        vm.prank(stranger);
        vm.expectRevert();
        escrow.refund(jobId);

        uint256 before = client.balance;
        vm.prank(client);
        escrow.refund(jobId);
        assertEq(client.balance, before + 2 ether, "client refunded in full");
    }

    function testDoubleFundReverts() public {
        _fund();
        vm.prank(client);
        vm.expectRevert();
        escrow.fund{value: 1 ether}(jobId, worker, block.timestamp + 1 days, checklistHash);
    }
}
