"""A compact model of heads-up no-limit betting, for solvers.

game.Game plays hands with Player objects, a deck and events, which is right for playing but
far too slow to search millions of betting sequences. This module models only the betting of
one heads-up hand, as a plain tuple of ints, by the rules Game plays: who acts, what is legal,
when a street ends, and what each player wins. Cards aren't part of it; a solver deals them separately and says who
won the showdown. tests/test_solver_game.py and solver_check.py check it against Game.

Seat 0 is the button. Heads-up the button posts the small blind and acts first before the
flop, and seat 1, the big blind, acts first after it. Hands are played with blinds only, no
antes.

A state is a tuple:
    (street, folded, chips, round, hand, bet, min_raise, to_act, big_blind)
street counts PREFLOP 0 to RIVER 3, then SHOWDOWN. folded is the seat that folded, or -1.
chips, round and hand are pairs: each seat's chips behind, what it has put in this betting
round, and what it has put in this hand. bet is the bet to match this round and min_raise the
least a raise must add to it. to_act is the seats still to act this round, in order; its
first one acts next. big_blind is the least a bet must be on every street.

Game also keeps the bet each player faced after acting, since a short all-in raise doesn't
reopen the betting for players who have acted. Heads-up that never matters: the short raiser
is all in, and nobody may raise an all-in player, so the model leaves it out.
"""
PREFLOP, FLOP, TURN, RIVER, SHOWDOWN = range(5)

FOLD, CHECK, CALL, RAISE = range(4)


def start(chips: tuple[int, int], small_blind: int, big_blind: int):
    """The state once the blinds are in, with chips the seats' stacks before them. A stack
    shorter than its blind posts all it has."""
    if min(chips) < 1:
        raise ValueError(f"Both seats need chips to play a hand, got {chips}.")
    if not 0 < small_blind <= big_blind:
        raise ValueError(f"Blinds must be 0 < small <= big, got {small_blind} and {big_blind}.")
    posted = (min(chips[0], small_blind), min(chips[1], big_blind))
    behind = (chips[0] - posted[0], chips[1] - posted[1])
    state = (PREFLOP, -1, behind, posted, posted, big_blind, big_blind,
             tuple(seat for seat in (0, 1) if behind[seat] > 0), big_blind)
    return _settle(state)


def actor(state):
    """The seat to act, or None when the hand is over."""
    return None if state[0] == SHOWDOWN else state[7][0]


def is_over(state):
    return state[0] == SHOWDOWN


def legal(state):
    """What the seat to act may do, as (can_check, to_call, min_raise_to, max_raise_to), like
    table_view.LegalActions: to_call is capped at its chips, and the raise totals are None
    when it can't raise. Folding is always allowed."""
    _, _, chips, round_, _, bet, min_raise, to_act, _ = state
    seat = to_act[0]
    all_in = round_[seat] + chips[seat]
    to_call = min(bet - round_[seat], chips[seat])
    low = high = None
    if _can_raise(chips, round_, bet, seat, all_in):
        low, high = min(bet + min_raise, all_in), all_in
    return round_[seat] == bet, to_call, low, high


def _can_raise(chips, round_, bet, seat, amount):
    # Nobody could call a raise from an all-in opponent.
    return chips[1 - seat] > 0 and bet < amount <= round_[seat] + chips[seat]


def apply(state, action: int, amount: int = 0):
    """The state after the seat to act does action. amount is the total to raise to this
    round, and is ignored for the other actions. An illegal action, or any action once the
    hand is over, raises ValueError."""
    if is_over(state):
        raise ValueError("The hand is over.")
    street, _, chips, round_, hand, bet, min_raise, to_act, big_blind = state
    seat = to_act[0]
    can_check = round_[seat] == bet
    if action == FOLD:
        return (SHOWDOWN, seat, chips, round_, hand, bet, min_raise, (), big_blind)
    if action == CHECK:
        if not can_check:
            raise ValueError("Can't check facing a bet.")
        pay, raised = 0, False
    elif action == CALL:
        if can_check:
            raise ValueError("Nothing to call; check instead.")
        pay, raised = min(bet - round_[seat], chips[seat]), False
    elif action == RAISE:
        all_in = round_[seat] + chips[seat]
        if (not _can_raise(chips, round_, bet, seat, amount)
                or amount < bet + min_raise and amount != all_in):
            raise ValueError(f"Can't raise to {amount} here.")
        min_raise = max(min_raise, amount - bet)
        bet = amount
        pay, raised = amount - round_[seat], True
    else:
        raise ValueError(f"Unknown action {action}.")
    chips = _add(chips, seat, -pay)
    round_ = _add(round_, seat, pay)
    hand = _add(hand, seat, pay)
    # A raise is never into an all-in seat, so the other seat always gets to answer it.
    to_act = (1 - seat,) if raised else to_act[1:]
    return _settle((street, -1, chips, round_, hand, bet, min_raise, to_act, big_blind))


def _settle(state):
    """Moves past betting rounds that are over, to the next decision or the end of the
    hand, as Game._run_betting_round and play_hand do."""
    while True:
        street, _, chips, round_, hand, bet, min_raise, to_act, big_blind = state
        if to_act:
            seat = to_act[0]
            # Once the other seat can't act, a seat that has matched the bet has nothing left
            # to do.
            if chips[1 - seat] > 0 or round_[seat] < bet:
                return state
        if street == RIVER:
            return (SHOWDOWN, -1, chips, round_, hand, bet, min_raise, (), big_blind)
        # The next street: seat 1 acts first, and a seat with no chips doesn't act at all.
        state = (street + 1, -1, chips, (0, 0), hand, 0, big_blind,
                 tuple(seat for seat in (1, 0) if chips[seat] > 0), big_blind)


def won(state, showdown: int = 0):
    """What seat 0 wins from seat 1 in a finished hand, in chips; seat 1 wins the opposite.
    showdown is 1 if seat 0's hand is best, -1 if seat 1's, and 0 for a tie, and only counts
    when nobody folded. Chips a seat put in past what the other matched go back to it, even
    when it folded, as Game pays them."""
    if state[0] != SHOWDOWN:
        raise ValueError("The hand isn't over.")
    folded, matched = state[1], min(state[4])
    if folded != -1:
        # The seat still in wins only what it matched; the rest goes back to the folder.
        return matched if folded == 1 else -matched
    return showdown * matched


def _add(pair, seat, amount):
    return (pair[0] + amount, pair[1]) if seat == 0 else (pair[0], pair[1] + amount)


def abstract_actions(state, fractions: tuple[float, ...] = (0.5, 1.0)):
    """The seat to act's actions in an abstract game with a few bet sizes, as (action, amount)
    pairs: fold when facing a bet, check or call, a raise to each fraction of the pot after
    calling, and all in. Raises are kept inside the legal range and listed once each, smallest
    first."""
    can_check, to_call, low, high = legal(state)
    actions = [(CHECK, 0)] if can_check else [(FOLD, 0), (CALL, 0)]
    if low is not None:
        pot = state[4][0] + state[4][1] + to_call
        totals = {max(low, min(high, state[5] + round(fraction * pot))) for fraction in fractions}
        actions += [(RAISE, total) for total in sorted(totals | {high})]
    return actions
