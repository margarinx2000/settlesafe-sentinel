#![no_std]
//! SettleSafe demo token — a minimal CIS-2 contract whose wire types match
//! the `settlesafe_escrow` contract exactly: token ids are `TokenIdU64`
//! (the escrowed asset is id 0) and amounts are `TokenAmountU256`.
//!
//! The upstream `cis2-multi` example cannot be used here: its current
//! revision uses `TokenIdU8`/`TokenAmountU64`, whose serialised transfer
//! parameters the escrow's `onReceivingCIS2` hook cannot parse.
//!
//! Entrypoints: `mint` (admin only), `transfer` (with the CIS-2 receiver
//! hook), `balanceOf`, `tokenMetadata`, `supports`, `updateOperator`,
//! `operatorOf`.

use concordium_cis2::*;
use concordium_std::*;

type ContractTokenId = TokenIdU64;
type ContractTokenAmount = TokenAmountU256;

/// The only token id this contract issues.
const TOKEN_ID: u64 = 0;

/// Metadata URL reported for token id 0.
const METADATA_URL: &str =
    "https://margarinx2000.github.io/settlesafe-sentinel/token-metadata.json";

#[derive(Debug, PartialEq, Eq, Reject, Serial)]
enum Error {
    /// Only the admin (init originator) may mint.
    NotAdmin,
    /// A transfer named a token id other than 0.
    UnknownToken,
    /// The sender is neither the owner of the funds nor an operator.
    NotOperator,
    /// A contract receiver rejected the transfer in its hook.
    ReceiverRejected,
    /// The sender's balance is below the transfer amount.
    InsufficientFunds,
}

type ContractError = Cis2Error<Error>;
type ContractResult<A> = Result<A, ContractError>;

impl From<Error> for ContractError {
    fn from(e: Error) -> Self {
        Cis2Error::Custom(e)
    }
}

#[derive(Serial, DeserialWithState)]
struct State {
    /// The init originator; the only account allowed to mint.
    admin: AccountAddress,
    /// Balance per holder address (token id is always 0).
    balances: StateMap<Address, ContractTokenAmount>,
    /// Operators per owner address.
    operators: StateMap<Address, StateSet<Address>>,
}

impl State {
    fn balance(&self, who: &Address) -> ContractTokenAmount {
        self.balances
            .get(who)
            .map(|b| *b)
            .unwrap_or_else(ContractTokenAmount::default)
    }

    fn is_operator(&self, owner: &Address, operator: &Address) -> bool {
        match self.operators.get(owner) {
            Some(set) => set.contains(operator),
            None => false,
        }
    }
}

/// Parameter for `mint`.
#[derive(Serial, Deserial, SchemaType)]
struct MintParams {
    /// Who receives the new tokens.
    to: Address,
    /// How many tokens to create.
    amount: ContractTokenAmount,
}

#[init(contract = "settlesafe_token")]
fn init(
    ctx: &InitContext,
    state_builder: &mut StateBuilder,
) -> InitResult<State> {
    Ok(State {
        admin: ctx.init_origin(),
        balances: state_builder.new_map(),
        operators: state_builder.new_map(),
    })
}

/// Mint new tokens. Admin only. Logs the CIS-2 `Mint` and `TokenMetadata`
/// events.
#[receive(contract = "settlesafe_token", name = "mint", mutable, enable_logger)]
fn mint(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut impl HasLogger,
) -> ReceiveResult<()> {
    let params: MintParams = ctx.parameter_cursor().get()?;
    let sender = match ctx.sender() {
        Address::Account(a) => a,
        Address::Contract(_) => return Err(Error::NotAdmin.into()),
    };
    ensure!(sender == host.state().admin, Error::NotAdmin.into());

    let mut balance = host
        .state_mut()
        .balances
        .entry(params.to)
        .or_insert_with(ContractTokenAmount::default);
    *balance += params.amount;

    logger.log(&Cis2Event::<ContractTokenId, ContractTokenAmount>::Mint(MintEvent {
        token_id: TokenIdU64(TOKEN_ID),
        amount: params.amount,
        owner: params.to,
    }))?;
    logger.log(&Cis2Event::<ContractTokenId, ContractTokenAmount>::TokenMetadata(
        TokenMetadataEvent {
            token_id: TokenIdU64(TOKEN_ID),
            metadata_url: MetadataUrl {
                url: METADATA_URL.to_string(),
                hash: None,
            },
        },
    ))?;
    Ok(())
}

/// CIS-2 transfer. Moves balances and, for contract receivers, invokes the
/// `onReceivingCIS2` hook with the transfer's additional data.
#[receive(contract = "settlesafe_token", name = "transfer", mutable, enable_logger)]
fn transfer(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut impl HasLogger,
) -> ReceiveResult<()> {
    let params: TransferParams<ContractTokenId, ContractTokenAmount> =
        ctx.parameter_cursor().get()?;
    let sender = ctx.sender();

    for transfer in params.0 {
        ensure!(transfer.token_id == TokenIdU64(TOKEN_ID), Error::UnknownToken.into());
        ensure!(
            sender == transfer.from || host.state().is_operator(&transfer.from, &sender),
            Error::NotOperator.into()
        );

        // Move the balance (the two map entries are touched in separate
        // scopes: an entry guard holds the map borrow while it is alive).
        {
            let state = host.state_mut();
            ensure!(
                state.balance(&transfer.from) >= transfer.amount,
                Error::InsufficientFunds.into()
            );
            {
                let mut from_balance = state
                    .balances
                    .entry(transfer.from)
                    .or_insert_with(ContractTokenAmount::default);
                *from_balance -= transfer.amount;
            }
            {
                let mut to_balance = state
                    .balances
                    .entry(transfer.to.address())
                    .or_insert_with(ContractTokenAmount::default);
                *to_balance += transfer.amount;
            }
        }

        logger.log(&Cis2Event::<ContractTokenId, ContractTokenAmount>::Transfer(
            TransferEvent {
                token_id: transfer.token_id,
                amount: transfer.amount,
                from: transfer.from,
                to: transfer.to.address(),
            },
        ))?;

        // Notify contract receivers through the CIS-2 hook.
        if let Receiver::Contract(address, function) = transfer.to {
            let hook_params = OnReceivingCis2Params {
                token_id: transfer.token_id,
                amount: transfer.amount,
                from: transfer.from,
                data: transfer.data,
            };
            host.invoke_contract(
                &address,
                &hook_params,
                function.as_entrypoint_name(),
                Amount::zero(),
            )
            .map_err(|_| Error::ReceiverRejected)?;
        }
    }
    Ok(())
}

/// CIS-2 balance query.
#[receive(contract = "settlesafe_token", name = "balanceOf")]
fn balance_of(
    ctx: &ReceiveContext,
    host: &Host<State>,
) -> ReceiveResult<BalanceOfQueryResponse<ContractTokenAmount>> {
    let params: BalanceOfQueryParams<ContractTokenId> = ctx.parameter_cursor().get()?;
    let mut results = Vec::with_capacity(params.queries.len());
    for query in params.queries {
        ensure!(query.token_id == TokenIdU64(TOKEN_ID), Error::UnknownToken.into());
        results.push(host.state().balance(&query.address));
    }
    Ok(BalanceOfQueryResponse(results))
}

/// CIS-2 token metadata query.
#[receive(contract = "settlesafe_token", name = "tokenMetadata")]
fn token_metadata(
    ctx: &ReceiveContext,
    _host: &Host<State>,
) -> ReceiveResult<TokenMetadataQueryResponse> {
    let params: TokenMetadataQueryParams<ContractTokenId> = ctx.parameter_cursor().get()?;
    let mut results = Vec::with_capacity(params.queries.len());
    for token_id in params.queries {
        ensure!(token_id == TokenIdU64(TOKEN_ID), Error::UnknownToken.into());
        results.push(MetadataUrl {
            url: METADATA_URL.to_string(),
            hash: None,
        });
    }
    Ok(TokenMetadataQueryResponse(results))
}

/// CIS-0 supports query: this contract implements CIS-2.
#[receive(contract = "settlesafe_token", name = "supports")]
fn supports(
    ctx: &ReceiveContext,
    _host: &Host<State>,
) -> ReceiveResult<SupportsQueryResponse> {
    let params: SupportsQueryParams = ctx.parameter_cursor().get()?;
    let mut results = Vec::with_capacity(params.queries.len());
    for standard in params.queries {
        let result = if standard == StandardIdentifierOwned::new_unchecked("CIS-2".to_string()) {
            SupportResult::Support
        } else {
            SupportResult::NoSupport
        };
        results.push(result);
    }
    Ok(SupportsQueryResponse {
        results,
    })
}

/// CIS-2 operator management.
#[receive(contract = "settlesafe_token", name = "updateOperator", mutable, enable_logger)]
fn update_operator(
    ctx: &ReceiveContext,
    host: &mut Host<State>,
    logger: &mut impl HasLogger,
) -> ReceiveResult<()> {
    let params: UpdateOperatorParams = ctx.parameter_cursor().get()?;
    let sender = ctx.sender();
    for update in params.0 {
        match update.update {
            OperatorUpdate::Add => {
                let (state, builder) = host.state_and_builder();
                let mut set = state
                    .operators
                    .entry(sender)
                    .or_insert_with(|| builder.new_set());
                set.insert(update.operator);
            }
            OperatorUpdate::Remove => {
                if let Some(mut set) = host.state_mut().operators.get_mut(&sender) {
                    set.remove(&update.operator);
                }
            }
        }
        logger.log(&Cis2Event::<ContractTokenId, ContractTokenAmount>::UpdateOperator(
            UpdateOperatorEvent {
                owner: sender,
                operator: update.operator,
                update: update.update,
            },
        ))?;
    }
    Ok(())
}

/// CIS-2 operator query.
#[receive(contract = "settlesafe_token", name = "operatorOf")]
fn operator_of(
    ctx: &ReceiveContext,
    host: &Host<State>,
) -> ReceiveResult<OperatorOfQueryResponse> {
    let params: OperatorOfQueryParams = ctx.parameter_cursor().get()?;
    let mut results = Vec::with_capacity(params.queries.len());
    for query in params.queries {
        results.push(host.state().is_operator(&query.owner, &query.address));
    }
    Ok(OperatorOfQueryResponse(results))
}
