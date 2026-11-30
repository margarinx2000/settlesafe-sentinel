//! SettleSafe Sentinel — escrow contract for agent-to-agent commerce on
//! Concordium.
//!
//! A Rust port of the SettleSafeEscrow state machine (the Aevum Solidity
//! contract is the behavioural specification):
//!
//! ```text
//! Created ──fund (CIS-2 transfer + hook)──▶ Funded ──deliver──▶ Delivered
//!   │                                          │                    │
//!   └──cancel──▶ Cancelled                     │                    ├─ release / claimAfterReview ─▶ Released
//!                                              ├─ release ──────────┤
//!                                              ├─ refundAfterDeadline ─▶ Refunded
//!                                              └─ raiseDispute ─▶ Disputed ──resolveDispute─▶ Released | Refunded
//! ```
//!
//! Rules carried over from the specification:
//! - The buyer funds at or before the pay deadline; the seller delivers at
//!   or before the delivery deadline; delivery opens a review window.
//! - Silence is acceptance: after the review window the seller can claim.
//! - If the seller never delivers, anyone can trigger the buyer's refund
//!   after the delivery deadline (funds can only ever go back to the buyer).
//! - Either party can freeze a funded/delivered job into a dispute. The
//!   per-job arbiter is neutral and can only choose pay-seller or
//!   refund-buyer — never redirect funds elsewhere.
//! - Checks-effects-interactions: every state transition is written before
//!   the CIS-2 payout call, and a failed payout reverts the transaction.
//!
//! Concordium additions (see BUILD-PLAN.md):
//! - `create` binds both parties' CIS-8004 Agent Registry token ids into
//!   the job and into every event, so the audit trail is identity-anchored.
//! - The `audit` entrypoint lets the Sentinel operator (the account that
//!   initialised the contract) anchor the SHA-256 hash of each off-chain
//!   policy decision on-chain, per job, in order.

#![no_std]

use concordium_cis2::{
    AdditionalData, Cis2Client, Cis2Error, OnReceivingCis2DataParams, Receiver, TokenAmountU256,
    TokenIdU64, Transfer,
};
use concordium_std::*;

/// Name of the contract as deployed.
pub const CONTRACT_NAME: &str = "settlesafe_escrow";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

/// Lifecycle of one escrow job. Mirrors the specification's `Status` enum,
/// with `Resolved` folded into the terminal Released/Refunded outcomes.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serial, Deserial, SchemaType)]
pub enum Status {
    /// Created, waiting for the buyer to fund.
    Created,
    /// Funded, waiting for the seller to deliver.
    Funded,
    /// Delivered, the buyer's review window is running.
    Delivered,
    /// Terminal: the seller was paid.
    Released,
    /// Terminal: the buyer was refunded.
    Refunded,
    /// Terminal: cancelled before funding; no funds ever moved.
    Cancelled,
    /// Frozen for the arbiter; remembers the status it came from.
    Disputed,
}

/// One escrow job (an "invoice" in the specification's language).
#[derive(Debug, Clone, PartialEq, Eq, Serial, Deserial, SchemaType)]
pub struct Job {
    /// The paying agent's account.
    pub buyer: AccountAddress,
    /// The delivering agent's account.
    pub seller: AccountAddress,
    /// Neutral third party; can only pay the seller or refund the buyer.
    pub arbiter: AccountAddress,
    /// The CIS-2 token contract holding the escrowed asset.
    pub token: ContractAddress,
    /// The CIS-2 token id of the escrowed asset.
    pub token_id: TokenIdU64,
    /// The escrowed amount.
    pub amount: TokenAmountU256,
    /// Current lifecycle status.
    pub status: Status,
    /// Status the job was in when a dispute was raised (only meaningful
    /// while `status == Disputed`); kept for audit fidelity with the spec.
    pub status_before_dispute: Option<Status>,
    /// Fund at or before this timestamp.
    pub pay_deadline: Timestamp,
    /// Seller must deliver at or before this timestamp.
    pub deliver_deadline: Timestamp,
    /// Set on delivery: the buyer may review until this timestamp.
    pub review_deadline: Option<Timestamp>,
    /// Seconds the buyer gets to review after delivery.
    pub review_window_secs: u64,
    /// Buyer's CIS-8004 Agent Registry token id.
    pub buyer_agent_id: u64,
    /// Seller's CIS-8004 Agent Registry token id.
    pub seller_agent_id: u64,
}

/// A payout instruction produced by a state transition. The entrypoint
/// wrapper executes it as a CIS-2 transfer out of this contract *after*
/// the state change has been written (checks-effects-interactions).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Payout {
    /// Token contract to call.
    pub token: ContractAddress,
    /// Token id to pay out.
    pub token_id: TokenIdU64,
    /// Amount to pay out (always the full escrowed amount).
    pub amount: TokenAmountU256,
    /// The only possible payees: the seller (release) or the buyer (refund).
    pub to: AccountAddress,
}

/// Contract state.
#[derive(Serial, DeserialWithState)]
pub struct State {
    /// The Sentinel operator account (the init originator). Sole caller of
    /// the `audit` entrypoint.
    pub operator: AccountAddress,
    /// Next job id to hand out.
    pub next_job_id: u64,
    /// All jobs by id.
    pub jobs: StateMap<u64, Job>,
    /// On-chain audit anchors: per job, the ordered SHA-256 hashes of the
    /// Sentinel's policy decision records.
    pub audit_hashes: StateMap<u64, Vec<HashSha2256>>,
}

impl State {
    fn new(operator: AccountAddress, state_builder: &mut StateBuilder) -> Self {
        State {
            operator,
            next_job_id: 0,
            jobs: state_builder.new_map(),
            audit_hashes: state_builder.new_map(),
        }
    }

    fn get_job(&self, job_id: u64) -> Result<Job, Error> {
        match self.jobs.get(&job_id) {
            Some(job) => Ok((*job).clone()),
            None => Err(Error::JobNotFound),
        }
    }

    // -- State machine (pure logic; entrypoints are thin wrappers) --------

    /// Create a job in `Created`. The buyer is the transaction sender.
    /// Deadlines follow the specification: pay deadline = now + pay
    /// window; delivery deadline = pay deadline + delivery window.
    pub fn create_job(
        &mut self,
        buyer: AccountAddress,
        params: &CreateParams,
        now: Timestamp,
    ) -> Result<u64, Error> {
        ensure!(params.amount > TokenAmountU256::default(), Error::InvalidAmount);
        ensure!(
            params.pay_window_secs > 0
                && params.deliver_window_secs > 0
                && params.review_window_secs > 0,
            Error::InvalidWindows
        );
        let pay_deadline = add_secs(now, params.pay_window_secs)?;
        let deliver_deadline = add_secs(pay_deadline, params.deliver_window_secs)?;
        let job_id = self.next_job_id;
        let job = Job {
            buyer,
            seller: params.seller,
            arbiter: params.arbiter,
            token: params.token,
            token_id: params.token_id,
            amount: params.amount,
            status: Status::Created,
            status_before_dispute: None,
            pay_deadline,
            deliver_deadline,
            review_deadline: None,
            review_window_secs: params.review_window_secs,
            buyer_agent_id: params.buyer_agent_id,
            seller_agent_id: params.seller_agent_id,
        };
        let _ = self.jobs.insert(job_id, job);
        self.next_job_id += 1;
        Ok(job_id)
    }

    /// Fund a job. Called from the CIS-2 receiver hook, so the caller is
    /// the token contract itself; `from` is the previous token owner.
    pub fn fund_job(
        &mut self,
        job_id: u64,
        token_contract: ContractAddress,
        from: Address,
        token_id: TokenIdU64,
        amount: TokenAmountU256,
        now: Timestamp,
    ) -> Result<Job, Error> {
        let mut job = self.get_job(job_id)?;
        ensure!(job.status == Status::Created, Error::InvalidStatus);
        ensure!(token_contract == job.token, Error::WrongTokenContract);
        ensure!(from == Address::Account(job.buyer), Error::WrongFunder);
        ensure!(token_id == job.token_id, Error::WrongTokenId);
        ensure!(amount == job.amount, Error::WrongAmount);
        ensure!(now <= job.pay_deadline, Error::DeadlinePassed);
        job.status = Status::Funded;
        let _ = self.jobs.insert(job_id, job.clone());
        Ok(job)
    }

    /// Cancel an unfunded job. A party may cancel at any time before
    /// funding; anyone may cancel once the pay deadline has passed (no
    /// funds move either way).
    pub fn cancel_job(
        &mut self,
        job_id: u64,
        sender: AccountAddress,
        now: Timestamp,
    ) -> Result<Job, Error> {
        let mut job = self.get_job(job_id)?;
        ensure!(job.status == Status::Created, Error::InvalidStatus);
        let is_party =
            sender == job.buyer || sender == job.seller || sender == job.arbiter;
        ensure!(is_party || now > job.pay_deadline, Error::Unauthorized);
        job.status = Status::Cancelled;
        let _ = self.jobs.insert(job_id, job.clone());
        Ok(job)
    }

    /// Seller marks the work delivered; starts the buyer's review window.
    /// Returns the review deadline.
    pub fn deliver_job(
        &mut self,
        job_id: u64,
        sender: AccountAddress,
        now: Timestamp,
    ) -> Result<(Job, Timestamp), Error> {
        let mut job = self.get_job(job_id)?;
        ensure!(job.status == Status::Funded, Error::InvalidStatus);
        ensure!(sender == job.seller, Error::Unauthorized);
        ensure!(now <= job.deliver_deadline, Error::DeadlinePassed);
        let review_deadline = add_secs(now, job.review_window_secs)?;
        job.status = Status::Delivered;
        job.review_deadline = Some(review_deadline);
        let _ = self.jobs.insert(job_id, job.clone());
        Ok((job, review_deadline))
    }

    /// Buyer confirms and releases the escrow to the seller. Allowed from
    /// `Funded` (buyer satisfied early) or `Delivered`.
    pub fn release_job(
        &mut self,
        job_id: u64,
        sender: AccountAddress,
    ) -> Result<(Job, Payout), Error> {
        let mut job = self.get_job(job_id)?;
        ensure!(
            job.status == Status::Funded || job.status == Status::Delivered,
            Error::InvalidStatus
        );
        ensure!(sender == job.buyer, Error::Unauthorized);
        job.status = Status::Released;
        let _ = self.jobs.insert(job_id, job.clone());
        Ok((job.clone(), payout_to(&job, job.seller)))
    }

    /// Seller claims after the buyer let the review window expire —
    /// silence is acceptance.
    pub fn claim_after_review(
        &mut self,
        job_id: u64,
        sender: AccountAddress,
        now: Timestamp,
    ) -> Result<(Job, Payout), Error> {
        let mut job = self.get_job(job_id)?;
        ensure!(job.status == Status::Delivered, Error::InvalidStatus);
        ensure!(sender == job.seller, Error::Unauthorized);
        let review_deadline = job.review_deadline.ok_or(Error::InvalidStatus)?;
        ensure!(now > review_deadline, Error::DeadlineNotReached);
        job.status = Status::Released;
        let _ = self.jobs.insert(job_id, job.clone());
        Ok((job.clone(), payout_to(&job, job.seller)))
    }

    /// Refund the buyer when the seller never delivered by the delivery
    /// deadline. Callable by anyone once due — the money can only ever go
    /// back to the buyer.
    pub fn refund_after_deadline(
        &mut self,
        job_id: u64,
        now: Timestamp,
    ) -> Result<(Job, Payout), Error> {
        let mut job = self.get_job(job_id)?;
        ensure!(job.status == Status::Funded, Error::InvalidStatus);
        ensure!(now > job.deliver_deadline, Error::DeadlineNotReached);
        job.status = Status::Refunded;
        let _ = self.jobs.insert(job_id, job.clone());
        Ok((job.clone(), payout_to(&job, job.buyer)))
    }

    /// Freeze a funded or delivered job for the arbiter. Either party may
    /// raise a dispute; while disputed, no other transition runs.
    pub fn raise_dispute(
        &mut self,
        job_id: u64,
        sender: AccountAddress,
    ) -> Result<Job, Error> {
        let mut job = self.get_job(job_id)?;
        ensure!(
            job.status == Status::Funded || job.status == Status::Delivered,
            Error::InvalidStatus
        );
        ensure!(sender == job.buyer || sender == job.seller, Error::Unauthorized);
        job.status_before_dispute = Some(job.status);
        job.status = Status::Disputed;
        let _ = self.jobs.insert(job_id, job.clone());
        Ok(job)
    }

    /// Arbiter decides: pay the seller or refund the buyer. Those are the
    /// only two outcomes — the arbiter cannot take or redirect funds.
    pub fn resolve_dispute(
        &mut self,
        job_id: u64,
        sender: AccountAddress,
        release_to_seller: bool,
    ) -> Result<(Job, Payout), Error> {
        let mut job = self.get_job(job_id)?;
        ensure!(job.status == Status::Disputed, Error::InvalidStatus);
        ensure!(sender == job.arbiter, Error::Unauthorized);
        let payee = if release_to_seller {
            job.status = Status::Released;
            job.seller
        } else {
            job.status = Status::Refunded;
            job.buyer
        };
        let _ = self.jobs.insert(job_id, job.clone());
        Ok((job.clone(), payout_to(&job, payee)))
    }

    /// Anchor the SHA-256 hash of one policy decision for a job. Only the
    /// Sentinel operator may anchor. Returns the anchor's index in the
    /// job's ordered hash list.
    pub fn anchor_audit(
        &mut self,
        job_id: u64,
        sender: AccountAddress,
        decision_hash: HashSha2256,
    ) -> Result<u32, Error> {
        ensure!(sender == self.operator, Error::Unauthorized);
        // The job must exist: anchors are meaningless without a job.
        let _ = self.get_job(job_id)?;
        let mut hashes = match self.audit_hashes.get(&job_id) {
            Some(hashes) => (*hashes).clone(),
            None => Vec::new(),
        };
        hashes.push(decision_hash);
        let index = (hashes.len() - 1) as u32;
        let _ = self.audit_hashes.insert(job_id, hashes);
        Ok(index)
    }

    /// All audit anchors for a job, in anchoring order.
    pub fn audit_trail(&self, job_id: u64) -> Result<Vec<HashSha2256>, Error> {
        let _ = self.get_job(job_id)?;
        Ok(match self.audit_hashes.get(&job_id) {
            Some(hashes) => (*hashes).clone(),
            None => Vec::new(),
        })
    }
}

fn payout_to(job: &Job, to: AccountAddress) -> Payout {
    Payout {
        token: job.token,
        token_id: job.token_id,
        amount: job.amount,
        to,
    }
}

fn add_secs(t: Timestamp, secs: u64) -> Result<Timestamp, Error> {
    t.checked_add(Duration::from_seconds(secs)).ok_or(Error::DeadlineOverflow)
}

// ---------------------------------------------------------------------------
// Errors and events
// ---------------------------------------------------------------------------

/// Contract errors. Mirrors the specification's revert reasons.
#[derive(Debug, PartialEq, Eq, Reject, Serial, SchemaType)]
pub enum Error {
    /// No job with the given id.
    JobNotFound,
    /// The job is not in a status that allows this transition.
    InvalidStatus,
    /// The sender is not allowed to perform this transition.
    Unauthorized,
    /// A deadline that had to be met has passed.
    DeadlinePassed,
    /// A deadline that had to expire has not expired yet.
    DeadlineNotReached,
    /// All windows (pay / deliver / review) must be positive.
    InvalidWindows,
    /// The escrow amount must be positive.
    InvalidAmount,
    /// Funding arrived from a different token contract than the job's.
    WrongTokenContract,
    /// Funding carried a different token id than the job's.
    WrongTokenId,
    /// Funding carried a different amount than the job's.
    WrongAmount,
    /// Funding was not sent by the job's buyer.
    WrongFunder,
    /// The CIS-2 payout transfer failed.
    TransferFailed,
    /// Timestamp arithmetic overflowed.
    DeadlineOverflow,
}

/// Contract events: the on-chain audit trail of job transitions, plus the
/// audit-anchor event linking off-chain policy decisions to jobs. Both
/// parties' CIS-8004 registry token ids are bound into `JobCreated` so the
/// whole trail is identity-anchored.
#[derive(Debug, PartialEq, Eq, Serial, Deserial, SchemaType)]
pub enum Event {
    /// A job was created.
    JobCreated {
        /// Job id.
        job_id: u64,
        /// Buyer account.
        buyer: AccountAddress,
        /// Seller account.
        seller: AccountAddress,
        /// Arbiter account.
        arbiter: AccountAddress,
        /// Escrowed amount.
        amount: TokenAmountU256,
        /// Buyer's CIS-8004 registry token id.
        buyer_agent_id: u64,
        /// Seller's CIS-8004 registry token id.
        seller_agent_id: u64,
    },
    /// A job was funded by the buyer.
    JobFunded {
        /// Job id.
        job_id: u64,
    },
    /// An unfunded job was cancelled.
    JobCancelled {
        /// Job id.
        job_id: u64,
    },
    /// The seller delivered; the review window started.
    JobDelivered {
        /// Job id.
        job_id: u64,
        /// When the buyer's review window ends.
        review_deadline: Timestamp,
    },
    /// The escrow was paid out to the seller.
    JobReleased {
        /// Job id.
        job_id: u64,
        /// Payee (the seller).
        to: AccountAddress,
        /// Amount paid.
        amount: TokenAmountU256,
    },
    /// The escrow was refunded to the buyer.
    JobRefunded {
        /// Job id.
        job_id: u64,
        /// Payee (the buyer).
        to: AccountAddress,
        /// Amount refunded.
        amount: TokenAmountU256,
    },
    /// A party froze the job for the arbiter.
    DisputeRaised {
        /// Job id.
        job_id: u64,
        /// Who raised the dispute.
        by: AccountAddress,
    },
    /// The arbiter resolved the dispute.
    DisputeResolved {
        /// Job id.
        job_id: u64,
        /// True if the seller was paid, false if the buyer was refunded.
        release_to_seller: bool,
    },
    /// The Sentinel anchored a policy-decision hash for a job.
    AuditAnchored {
        /// Job id.
        job_id: u64,
        /// Index of the anchor in the job's ordered hash list.
        index: u32,
        /// SHA-256 hash of the off-chain policy decision record.
        decision_hash: HashSha2256,
    },
}

// ---------------------------------------------------------------------------
// Parameters
// ---------------------------------------------------------------------------

/// Parameter for `create`.
#[derive(Serial, Deserial, SchemaType)]
pub struct CreateParams {
    /// The delivering agent's account.
    pub seller: AccountAddress,
    /// Neutral arbiter account.
    pub arbiter: AccountAddress,
    /// CIS-2 token contract holding the escrowed asset.
    pub token: ContractAddress,
    /// CIS-2 token id of the escrowed asset.
    pub token_id: TokenIdU64,
    /// Escrowed amount.
    pub amount: TokenAmountU256,
    /// Buyer's CIS-8004 registry token id.
    pub buyer_agent_id: u64,
    /// Seller's CIS-8004 registry token id.
    pub seller_agent_id: u64,
    /// Seconds the buyer has to fund.
    pub pay_window_secs: u64,
    /// Seconds after the pay deadline the seller has to deliver.
    pub deliver_window_secs: u64,
    /// Seconds the buyer has to review after delivery.
    pub review_window_secs: u64,
}

/// Parameter for `resolveDispute`.
#[derive(Serial, Deserial, SchemaType)]
pub struct ResolveParams {
    /// Job id.
    pub job_id: u64,
    /// True to pay the seller, false to refund the buyer.
    pub release_to_seller: bool,
}

/// Parameter for `audit`.
#[derive(Serial, Deserial, SchemaType)]
pub struct AuditParams {
    /// Job id the decision belongs to.
    pub job_id: u64,
    /// SHA-256 hash of the off-chain policy decision record.
    pub decision_hash: HashSha2256,
}

// ---------------------------------------------------------------------------
// Entrypoints (thin wrappers over the state machine)
// ---------------------------------------------------------------------------

#[init(contract = "settlesafe_escrow")]
fn init(ctx: &InitContext, state_builder: &mut StateBuilder) -> InitResult<State> {
    Ok(State::new(ctx.init_origin(), state_builder))
}

/// Create a job. The sender is the buyer. Returns the new job id.
#[receive(contract = "settlesafe_escrow", name = "create", mutable)]
fn create(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
) -> ReceiveResult<u64> {
    let mut logger = Logger::default();
    let params: CreateParams = ctx.parameter_cursor().get()?;
    let buyer = sender_account(ctx)?;
    let job_id = host.state_mut().create_job(buyer, &params, ctx.metadata().slot_time())?;
    logger.log(&Event::JobCreated {
        job_id,
        buyer,
        seller: params.seller,
        arbiter: params.arbiter,
        amount: params.amount,
        buyer_agent_id: params.buyer_agent_id,
        seller_agent_id: params.seller_agent_id,
    })?;
    Ok(job_id)
}

/// CIS-2 receiver hook: the buyer funds a job by transferring the job's
/// token to this contract with the job id (a `u64`) as additional data.
#[receive(contract = "settlesafe_escrow", name = "onReceivingCIS2", mutable)]
fn on_receiving_cis2(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
) -> ReceiveResult<()> {
    let mut logger = Logger::default();
    let params: OnReceivingCis2DataParams<TokenIdU64, TokenAmountU256, u64> =
        ctx.parameter_cursor().get()?;
    let token_contract = match ctx.sender() {
        Address::Contract(contract) => contract,
        Address::Account(_) => return Err(Error::WrongTokenContract.into()),
    };
    host.state_mut().fund_job(
        params.data,
        token_contract,
        params.from,
        params.token_id,
        params.amount,
        ctx.metadata().slot_time(),
    )?;
    logger.log(&Event::JobFunded {
        job_id: params.data,
    })?;
    Ok(())
}

/// Cancel an unfunded job.
#[receive(contract = "settlesafe_escrow", name = "cancel", mutable)]
fn cancel(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
) -> ReceiveResult<()> {
    let mut logger = Logger::default();
    let job_id: u64 = ctx.parameter_cursor().get()?;
    let sender = sender_account(ctx)?;
    host.state_mut().cancel_job(job_id, sender, ctx.metadata().slot_time())?;
    logger.log(&Event::JobCancelled { job_id })?;
    Ok(())
}

/// Seller marks the job delivered. Returns the review deadline.
#[receive(contract = "settlesafe_escrow", name = "deliver", mutable)]
fn deliver(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
) -> ReceiveResult<Timestamp> {
    let mut logger = Logger::default();
    let job_id: u64 = ctx.parameter_cursor().get()?;
    let sender = sender_account(ctx)?;
    let (_job, review_deadline) =
        host.state_mut().deliver_job(job_id, sender, ctx.metadata().slot_time())?;
    logger.log(&Event::JobDelivered {
        job_id,
        review_deadline,
    })?;
    Ok(review_deadline)
}

/// Buyer releases the escrow to the seller.
#[receive(contract = "settlesafe_escrow", name = "release", mutable)]
fn release(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
) -> ReceiveResult<()> {
    let mut logger = Logger::default();
    let job_id: u64 = ctx.parameter_cursor().get()?;
    let sender = sender_account(ctx)?;
    let (_job, payout) = host.state_mut().release_job(job_id, sender)?;
    execute_payout(ctx, host, &payout)?;
    logger.log(&Event::JobReleased {
        job_id,
        to: payout.to,
        amount: payout.amount,
    })?;
    Ok(())
}

/// Seller claims the escrow after the review window expired.
#[receive(contract = "settlesafe_escrow", name = "claimAfterReview", mutable)]
fn claim_after_review(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
) -> ReceiveResult<()> {
    let mut logger = Logger::default();
    let job_id: u64 = ctx.parameter_cursor().get()?;
    let sender = sender_account(ctx)?;
    let (_job, payout) =
        host.state_mut().claim_after_review(job_id, sender, ctx.metadata().slot_time())?;
    execute_payout(ctx, host, &payout)?;
    logger.log(&Event::JobReleased {
        job_id,
        to: payout.to,
        amount: payout.amount,
    })?;
    Ok(())
}

/// Refund the buyer after the delivery deadline passed undelivered.
#[receive(contract = "settlesafe_escrow", name = "refundAfterDeadline", mutable)]
fn refund_after_deadline(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
) -> ReceiveResult<()> {
    let mut logger = Logger::default();
    let job_id: u64 = ctx.parameter_cursor().get()?;
    let (_job, payout) =
        host.state_mut().refund_after_deadline(job_id, ctx.metadata().slot_time())?;
    execute_payout(ctx, host, &payout)?;
    logger.log(&Event::JobRefunded {
        job_id,
        to: payout.to,
        amount: payout.amount,
    })?;
    Ok(())
}

/// Either party freezes a funded/delivered job for the arbiter.
#[receive(contract = "settlesafe_escrow", name = "raiseDispute", mutable)]
fn raise_dispute(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
) -> ReceiveResult<()> {
    let mut logger = Logger::default();
    let job_id: u64 = ctx.parameter_cursor().get()?;
    let sender = sender_account(ctx)?;
    host.state_mut().raise_dispute(job_id, sender)?;
    logger.log(&Event::DisputeRaised {
        job_id,
        by: sender,
    })?;
    Ok(())
}

/// Arbiter resolves a dispute: pay the seller or refund the buyer.
#[receive(contract = "settlesafe_escrow", name = "resolveDispute", mutable)]
fn resolve_dispute(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
) -> ReceiveResult<()> {
    let mut logger = Logger::default();
    let params: ResolveParams = ctx.parameter_cursor().get()?;
    let sender = sender_account(ctx)?;
    let (_job, payout) =
        host.state_mut().resolve_dispute(params.job_id, sender, params.release_to_seller)?;
    execute_payout(ctx, host, &payout)?;
    if params.release_to_seller {
        logger.log(&Event::JobReleased {
            job_id: params.job_id,
            to: payout.to,
            amount: payout.amount,
        })?;
    } else {
        logger.log(&Event::JobRefunded {
            job_id: params.job_id,
            to: payout.to,
            amount: payout.amount,
        })?;
    }
    logger.log(&Event::DisputeResolved {
        job_id: params.job_id,
        release_to_seller: params.release_to_seller,
    })?;
    Ok(())
}

/// Anchor the SHA-256 hash of a Sentinel policy decision for a job.
/// Only the operator (init originator) may call this. Returns the
/// anchor's index in the job's ordered hash list.
#[receive(contract = "settlesafe_escrow", name = "audit", mutable)]
fn audit(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
) -> ReceiveResult<u32> {
    let mut logger = Logger::default();
    let params: AuditParams = ctx.parameter_cursor().get()?;
    let sender = sender_account(ctx)?;
    let index = host.state_mut().anchor_audit(params.job_id, sender, params.decision_hash)?;
    logger.log(&Event::AuditAnchored {
        job_id: params.job_id,
        index,
        decision_hash: params.decision_hash,
    })?;
    Ok(index)
}

/// View a job by id.
#[receive(contract = "settlesafe_escrow", name = "viewJob")]
fn view_job(ctx: &ReceiveContext, host: &Host<State>) -> ReceiveResult<Job> {
    let job_id: u64 = ctx.parameter_cursor().get()?;
    Ok(host.state().get_job(job_id)?)
}

/// View a job's audit anchors, in anchoring order.
#[receive(contract = "settlesafe_escrow", name = "viewAudit")]
fn view_audit(ctx: &ReceiveContext, host: &Host<State>) -> ReceiveResult<Vec<HashSha2256>> {
    let job_id: u64 = ctx.parameter_cursor().get()?;
    Ok(host.state().audit_trail(job_id)?)
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/// The sender as an account address; contract senders are rejected for
/// entrypoints that act on behalf of a party or the operator.
fn sender_account(ctx: &ReceiveContext) -> Result<AccountAddress, Error> {
    match ctx.sender() {
        Address::Account(account) => Ok(account),
        Address::Contract(_) => Err(Error::Unauthorized),
    }
}

/// Execute a payout as a CIS-2 transfer from this contract to the payee.
/// Runs *after* the state transition has been written; a failure here
/// errors the entrypoint, reverting the whole transaction.
fn execute_payout(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    payout: &Payout,
) -> ReceiveResult<()> {
    let client = Cis2Client::new(payout.token);
    let transfer = Transfer {
        token_id: payout.token_id,
        amount: payout.amount,
        from: Address::Contract(ctx.self_address()),
        to: Receiver::Account(payout.to),
        data: AdditionalData::empty(),
    };
    // The returned `state_modified` flag is NOT a success signal: the node
    // reports `false` for this token's successful transfers (proven in
    // BUILD-LOG §6.5), so gating on it rejects every payout. `Ok(_)` from
    // the transfer is success — the pattern the official CIS-2 examples use.
    client
        .transfer::<State, TokenIdU64, TokenAmountU256, Cis2Error<()>>(host, transfer)
        .map_err(|_| Error::TransferFailed)?;
    Ok(())
}

// ---------------------------------------------------------------------------
// Tests — the specification's behavioural checklist, reproduced against the
// state machine. Entrypoint wrappers are thin; every rule lives in the
// `State` methods exercised here. Payouts are asserted as `Payout`
// instructions (payee + amount + token), which the wrappers execute via
// CIS-2 after the state transition.
// ---------------------------------------------------------------------------

#[concordium_cfg_test]
mod tests {
    use super::*;
    use primitive_types::U256;

    const OPERATOR: AccountAddress = AccountAddress([1u8; 32]);
    const BUYER: AccountAddress = AccountAddress([2u8; 32]);
    const SELLER: AccountAddress = AccountAddress([3u8; 32]);
    const ARBITER: AccountAddress = AccountAddress([4u8; 32]);
    const STRANGER: AccountAddress = AccountAddress([5u8; 32]);
    const TOKEN: ContractAddress = ContractAddress {
        index: 77,
        subindex: 0,
    };
    const OTHER_TOKEN: ContractAddress = ContractAddress {
        index: 78,
        subindex: 0,
    };
    const TOKEN_ID: TokenIdU64 = TokenIdU64(3);
    const BUYER_AGENT: u64 = 1001;
    const SELLER_AGENT: u64 = 1002;

    /// Base time for all tests: 2026-01-01T00:00:00Z in milliseconds.
    const T0: u64 = 1_767_225_600_000;
    const PAY_WINDOW: u64 = 3_600; // 1h
    const DELIVER_WINDOW: u64 = 7_200; // 2h
    const REVIEW_WINDOW: u64 = 1_800; // 30m

    fn amount(v: u64) -> TokenAmountU256 {
        TokenAmountU256(U256::from(v))
    }

    fn ts(millis: u64) -> Timestamp {
        Timestamp::from_timestamp_millis(millis)
    }

    fn t0() -> Timestamp {
        ts(T0)
    }

    fn after(secs: u64) -> Timestamp {
        ts(T0 + secs * 1_000)
    }

    fn test_state() -> State {
        let mut state_builder = StateBuilder::open(ExternStateApi::open());
        State::new(OPERATOR, &mut state_builder)
    }

    fn params() -> CreateParams {
        CreateParams {
            seller: SELLER,
            arbiter: ARBITER,
            token: TOKEN,
            token_id: TOKEN_ID,
            amount: amount(1_000),
            buyer_agent_id: BUYER_AGENT,
            seller_agent_id: SELLER_AGENT,
            pay_window_secs: PAY_WINDOW,
            deliver_window_secs: DELIVER_WINDOW,
            review_window_secs: REVIEW_WINDOW,
        }
    }

    /// A state with one job in `Created`, plus its id.
    fn created_state() -> (State, u64) {
        let mut state = test_state();
        let id = state.create_job(BUYER, &params(), t0()).expect("create");
        (state, id)
    }

    /// A state with one job in `Funded`, plus its id.
    fn funded_state() -> (State, u64) {
        let (mut state, id) = created_state();
        state
            .fund_job(id, TOKEN, Address::Account(BUYER), TOKEN_ID, amount(1_000), t0())
            .expect("fund");
        (state, id)
    }

    /// A state with one job in `Delivered` (delivered at T0 + 60s), plus id.
    fn delivered_state() -> (State, u64) {
        let (mut state, id) = funded_state();
        state.deliver_job(id, SELLER, after(60)).expect("deliver");
        (state, id)
    }

    // -- create -----------------------------------------------------------

    #[concordium_test]
    fn create_assigns_ids_and_deadlines() {
        let mut state = test_state();
        let id0 = state.create_job(BUYER, &params(), t0()).expect("create 0");
        let id1 = state.create_job(BUYER, &params(), t0()).expect("create 1");
        assert_eq!(id0, 0);
        assert_eq!(id1, 1);
        let job = state.get_job(id0).expect("job 0");
        assert_eq!(job.status, Status::Created);
        assert_eq!(job.buyer, BUYER);
        assert_eq!(job.seller, SELLER);
        assert_eq!(job.arbiter, ARBITER);
        assert_eq!(job.pay_deadline, after(PAY_WINDOW));
        assert_eq!(job.deliver_deadline, after(PAY_WINDOW + DELIVER_WINDOW));
        assert_eq!(job.review_deadline, None);
        assert_eq!(job.buyer_agent_id, BUYER_AGENT);
        assert_eq!(job.seller_agent_id, SELLER_AGENT);
    }

    #[concordium_test]
    fn create_rejects_zero_amount() {
        let mut state = test_state();
        let mut p = params();
        p.amount = amount(0);
        assert_eq!(state.create_job(BUYER, &p, t0()), Err(Error::InvalidAmount));
    }

    #[concordium_test]
    fn create_rejects_zero_windows() {
        let mut state = test_state();
        let mut p = params();
        p.pay_window_secs = 0;
        assert_eq!(state.create_job(BUYER, &p, t0()), Err(Error::InvalidWindows));
        let mut p = params();
        p.deliver_window_secs = 0;
        assert_eq!(state.create_job(BUYER, &p, t0()), Err(Error::InvalidWindows));
        let mut p = params();
        p.review_window_secs = 0;
        assert_eq!(state.create_job(BUYER, &p, t0()), Err(Error::InvalidWindows));
    }

    // -- fund (CIS-2 hook logic) ------------------------------------------

    #[concordium_test]
    fn fund_happy_path() {
        let (mut state, id) = created_state();
        let job = state
            .fund_job(id, TOKEN, Address::Account(BUYER), TOKEN_ID, amount(1_000), after(10))
            .expect("fund");
        assert_eq!(job.status, Status::Funded);
        assert_eq!(state.get_job(id).expect("job").status, Status::Funded);
    }

    #[concordium_test]
    fn fund_rejects_wrong_token_contract() {
        let (mut state, id) = created_state();
        assert_eq!(
            state.fund_job(id, OTHER_TOKEN, Address::Account(BUYER), TOKEN_ID, amount(1_000), t0()),
            Err(Error::WrongTokenContract)
        );
    }

    #[concordium_test]
    fn fund_rejects_non_buyer() {
        let (mut state, id) = created_state();
        assert_eq!(
            state.fund_job(id, TOKEN, Address::Account(SELLER), TOKEN_ID, amount(1_000), t0()),
            Err(Error::WrongFunder)
        );
    }

    #[concordium_test]
    fn fund_rejects_wrong_token_id_and_amount() {
        let (mut state, id) = created_state();
        assert_eq!(
            state.fund_job(id, TOKEN, Address::Account(BUYER), TokenIdU64(9), amount(1_000), t0()),
            Err(Error::WrongTokenId)
        );
        assert_eq!(
            state.fund_job(id, TOKEN, Address::Account(BUYER), TOKEN_ID, amount(999), t0()),
            Err(Error::WrongAmount)
        );
    }

    #[concordium_test]
    fn fund_rejects_after_pay_deadline() {
        let (mut state, id) = created_state();
        assert_eq!(
            state.fund_job(
                id,
                TOKEN,
                Address::Account(BUYER),
                TOKEN_ID,
                amount(1_000),
                after(PAY_WINDOW + 1)
            ),
            Err(Error::DeadlinePassed)
        );
    }

    #[concordium_test]
    fn fund_rejects_second_funding() {
        let (mut state, id) = funded_state();
        assert_eq!(
            state.fund_job(id, TOKEN, Address::Account(BUYER), TOKEN_ID, amount(1_000), t0()),
            Err(Error::InvalidStatus)
        );
    }

    // -- cancel -------------------------------------------------------------

    #[concordium_test]
    fn cancel_by_party_before_funding() {
        let (mut state, id) = created_state();
        let job = state.cancel_job(id, SELLER, t0()).expect("cancel");
        assert_eq!(job.status, Status::Cancelled);
    }

    #[concordium_test]
    fn cancel_by_stranger_needs_expired_pay_deadline() {
        let (mut state, id) = created_state();
        assert_eq!(state.cancel_job(id, STRANGER, t0()), Err(Error::Unauthorized));
        let job = state
            .cancel_job(id, STRANGER, after(PAY_WINDOW + 1))
            .expect("cancel after expiry");
        assert_eq!(job.status, Status::Cancelled);
    }

    #[concordium_test]
    fn cancel_rejects_funded_job() {
        let (mut state, id) = funded_state();
        assert_eq!(state.cancel_job(id, BUYER, t0()), Err(Error::InvalidStatus));
    }

    // -- deliver ------------------------------------------------------------

    #[concordium_test]
    fn deliver_happy_path_sets_review_deadline() {
        let (mut state, id) = funded_state();
        let (job, review_deadline) = state.deliver_job(id, SELLER, after(60)).expect("deliver");
        assert_eq!(job.status, Status::Delivered);
        assert_eq!(review_deadline, after(60 + REVIEW_WINDOW));
        assert_eq!(job.review_deadline, Some(review_deadline));
    }

    #[concordium_test]
    fn deliver_rejects_non_seller() {
        let (mut state, id) = funded_state();
        assert_eq!(state.deliver_job(id, BUYER, t0()), Err(Error::Unauthorized));
    }

    #[concordium_test]
    fn deliver_rejects_after_delivery_deadline() {
        let (mut state, id) = funded_state();
        assert_eq!(
            state.deliver_job(id, SELLER, after(PAY_WINDOW + DELIVER_WINDOW + 1)),
            Err(Error::DeadlinePassed)
        );
    }

    // -- release --------------------------------------------------------------

    #[concordium_test]
    fn release_from_funded_pays_seller() {
        let (mut state, id) = funded_state();
        let (job, payout) = state.release_job(id, BUYER).expect("release");
        assert_eq!(job.status, Status::Released);
        assert_eq!(payout.to, SELLER);
        assert_eq!(payout.amount, amount(1_000));
        assert_eq!(payout.token, TOKEN);
        assert_eq!(payout.token_id, TOKEN_ID);
    }

    #[concordium_test]
    fn release_from_delivered_pays_seller() {
        let (mut state, id) = delivered_state();
        let (job, payout) = state.release_job(id, BUYER).expect("release");
        assert_eq!(job.status, Status::Released);
        assert_eq!(payout.to, SELLER);
    }

    #[concordium_test]
    fn release_rejects_non_buyer_and_double_release() {
        let (mut state, id) = funded_state();
        assert_eq!(state.release_job(id, SELLER), Err(Error::Unauthorized));
        state.release_job(id, BUYER).expect("release");
        assert_eq!(state.release_job(id, BUYER), Err(Error::InvalidStatus));
    }

    // -- claim after review ---------------------------------------------------

    #[concordium_test]
    fn claim_after_review_window_pays_seller() {
        let (mut state, id) = delivered_state();
        // Delivered at T0+60, review window is REVIEW_WINDOW seconds.
        assert_eq!(
            state.claim_after_review(id, SELLER, after(60 + REVIEW_WINDOW)),
            Err(Error::DeadlineNotReached)
        );
        let (job, payout) = state
            .claim_after_review(id, SELLER, after(60 + REVIEW_WINDOW + 1))
            .expect("claim");
        assert_eq!(job.status, Status::Released);
        assert_eq!(payout.to, SELLER);
        assert_eq!(payout.amount, amount(1_000));
    }

    #[concordium_test]
    fn claim_rejects_non_seller_and_undelivered() {
        let (mut state, id) = delivered_state();
        assert_eq!(
            state.claim_after_review(id, BUYER, after(60 + REVIEW_WINDOW + 1)),
            Err(Error::Unauthorized)
        );
        let (mut state2, id2) = funded_state();
        assert_eq!(
            state2.claim_after_review(id2, SELLER, after(PAY_WINDOW + DELIVER_WINDOW + 1)),
            Err(Error::InvalidStatus)
        );
    }

    // -- refund after deadline --------------------------------------------------

    #[concordium_test]
    fn refund_after_delivery_deadline_pays_buyer() {
        let (mut state, id) = funded_state();
        assert_eq!(
            state.refund_after_deadline(id, after(PAY_WINDOW + DELIVER_WINDOW)),
            Err(Error::DeadlineNotReached)
        );
        let (job, payout) = state
            .refund_after_deadline(id, after(PAY_WINDOW + DELIVER_WINDOW + 1))
            .expect("refund");
        assert_eq!(job.status, Status::Refunded);
        assert_eq!(payout.to, BUYER);
        assert_eq!(payout.amount, amount(1_000));
    }

    #[concordium_test]
    fn refund_rejects_delivered_job() {
        let (mut state, id) = delivered_state();
        assert_eq!(
            state.refund_after_deadline(id, after(PAY_WINDOW + DELIVER_WINDOW + 1)),
            Err(Error::InvalidStatus)
        );
    }

    // -- disputes ---------------------------------------------------------------

    #[concordium_test]
    fn dispute_from_funded_resolves_to_seller() {
        let (mut state, id) = funded_state();
        let job = state.raise_dispute(id, SELLER).expect("dispute");
        assert_eq!(job.status, Status::Disputed);
        assert_eq!(job.status_before_dispute, Some(Status::Funded));
        let (job, payout) = state.resolve_dispute(id, ARBITER, true).expect("resolve");
        assert_eq!(job.status, Status::Released);
        assert_eq!(payout.to, SELLER);
    }

    #[concordium_test]
    fn dispute_from_delivered_resolves_to_buyer() {
        let (mut state, id) = delivered_state();
        let job = state.raise_dispute(id, BUYER).expect("dispute");
        assert_eq!(job.status_before_dispute, Some(Status::Delivered));
        let (job, payout) = state.resolve_dispute(id, ARBITER, false).expect("resolve");
        assert_eq!(job.status, Status::Refunded);
        assert_eq!(payout.to, BUYER);
        assert_eq!(payout.amount, amount(1_000));
    }

    #[concordium_test]
    fn dispute_rejects_strangers_and_wrong_states() {
        let (mut state, id) = created_state();
        // Nothing to dispute before funding.
        assert_eq!(state.raise_dispute(id, BUYER), Err(Error::InvalidStatus));
        let (mut state, id) = funded_state();
        // Only a party may dispute.
        assert_eq!(state.raise_dispute(id, STRANGER), Err(Error::Unauthorized));
        state.raise_dispute(id, BUYER).expect("dispute");
        // Only the arbiter may resolve.
        assert_eq!(state.resolve_dispute(id, BUYER, true), Err(Error::Unauthorized));
        // While disputed, other transitions are frozen.
        assert_eq!(state.release_job(id, BUYER), Err(Error::InvalidStatus));
    }

    // -- audit anchors ------------------------------------------------------------

    #[concordium_test]
    fn audit_anchor_appends_in_order() {
        let (mut state, id) = created_state();
        let h1 = HashSha2256([7u8; 32]);
        let h2 = HashSha2256([9u8; 32]);
        assert_eq!(state.anchor_audit(id, OPERATOR, h1), Ok(0));
        assert_eq!(state.anchor_audit(id, OPERATOR, h2), Ok(1));
        assert_eq!(state.audit_trail(id), Ok(vec![h1, h2]));
    }

    #[concordium_test]
    fn audit_anchor_rejects_non_operator_and_unknown_job() {
        let (mut state, id) = created_state();
        let h = HashSha2256([7u8; 32]);
        assert_eq!(state.anchor_audit(id, BUYER, h), Err(Error::Unauthorized));
        assert_eq!(state.anchor_audit(999, OPERATOR, h), Err(Error::JobNotFound));
        assert_eq!(state.audit_trail(999), Err(Error::JobNotFound));
        // A real job without anchors has an empty trail.
        assert_eq!(state.audit_trail(id), Ok(vec![]));
    }

    // -- unknown jobs ---------------------------------------------------------------

    #[concordium_test]
    fn unknown_job_rejected_everywhere() {
        let mut state = test_state();
        assert_eq!(state.get_job(42), Err(Error::JobNotFound));
        assert_eq!(state.cancel_job(42, BUYER, t0()), Err(Error::JobNotFound));
        assert_eq!(state.deliver_job(42, SELLER, t0()), Err(Error::JobNotFound));
        assert_eq!(state.release_job(42, BUYER), Err(Error::JobNotFound));
        assert_eq!(state.raise_dispute(42, BUYER), Err(Error::JobNotFound));
        assert_eq!(state.resolve_dispute(42, ARBITER, true), Err(Error::JobNotFound));
    }
}
