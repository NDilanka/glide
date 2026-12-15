//! Offline OSDP v0.1 framing and inbound action validation.

use std::collections::HashSet;

use prost::Message;

pub const VERSION: u32 = 1;
pub const MAX_PAYLOAD_BYTES: usize = 4 * 1024;
const MAX_ACTION_IDS: usize = 4096;

#[derive(Clone, PartialEq, Message)]
pub struct Envelope {
    #[prost(uint32, tag = "1")]
    pub version: u32,
    #[prost(bytes = "vec", tag = "2")]
    pub session_nonce: Vec<u8>,
    #[prost(uint64, tag = "3")]
    pub sequence: u64,
    #[prost(uint64, tag = "4")]
    pub clock_domain: u64,
    #[prost(uint64, optional, tag = "5")]
    pub monotonic_ns: Option<u64>,
    #[prost(uint64, optional, tag = "6")]
    pub epoch: Option<u64>,
    #[prost(oneof = "envelope::Body", tags = "7, 8")]
    pub body: Option<envelope::Body>,
}

pub mod envelope {
    #[derive(Clone, PartialEq, prost::Oneof)]
    pub enum Body {
        #[prost(message, tag = "7")]
        Hello(super::ClientHello),
        #[prost(message, tag = "8")]
        Action(super::Action),
    }
}

#[derive(Clone, PartialEq, Message)]
pub struct ClientHello {}

#[derive(Clone, PartialEq, Message)]
pub struct Action {
    #[prost(uint64, tag = "1")]
    pub id: u64,
    #[prost(enumeration = "Operation", tag = "2")]
    pub operation: i32,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, prost::Enumeration)]
#[repr(i32)]
pub enum Operation {
    Unspecified = 0,
    Click = 1,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WireError {
    Length,
    Malformed,
    Version,
    Session,
    Sequence,
    Clock,
    UnexpectedMessage,
    StaleEpoch,
    UnknownOperation,
    InvalidActionId,
    DuplicateAction,
    ActionLimit,
}

impl std::fmt::Display for WireError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{self:?}")
    }
}

impl std::error::Error for WireError {}

pub fn encode_frame(message: &Envelope) -> Result<Vec<u8>, WireError> {
    let length = message.encoded_len();
    if !(1..=MAX_PAYLOAD_BYTES).contains(&length) {
        return Err(WireError::Length);
    }
    let mut frame = Vec::with_capacity(4 + length);
    frame.extend_from_slice(&(length as u32).to_be_bytes());
    message.encode(&mut frame).map_err(|_| WireError::Length)?;
    Ok(frame)
}

/// Decodes one complete frame after checking its declared payload size.
pub fn decode_frame(frame: &[u8]) -> Result<Envelope, WireError> {
    let (header, payload) = frame.split_first_chunk::<4>().ok_or(WireError::Length)?;
    let length = u32::from_be_bytes(*header) as usize;
    if !(1..=MAX_PAYLOAD_BYTES).contains(&length) || payload.len() != length {
        return Err(WireError::Length);
    }
    let message = Envelope::decode(payload).map_err(|_| WireError::Malformed)?;
    if message.version != VERSION {
        return Err(WireError::Version);
    }
    Ok(message)
}

pub struct InboundSession {
    nonce: [u8; 16],
    clock_domain: u64,
    last_sequence: u64,
    action_ids: HashSet<u64>,
}

impl InboundSession {
    /// Checks the peer's Hello. The caller establishes a fresh nonce for each session.
    pub fn open(nonce: [u8; 16], hello_frame: &[u8]) -> Result<Self, WireError> {
        let hello = decode_frame(hello_frame)?;
        if nonce == [0; 16] || hello.session_nonce != nonce {
            return Err(WireError::Session);
        }
        if hello.sequence != 1 {
            return Err(WireError::Sequence);
        }
        if hello.clock_domain == 0 || hello.monotonic_ns.is_none() {
            return Err(WireError::Clock);
        }
        if !matches!(hello.body, Some(envelope::Body::Hello(_))) || hello.epoch.is_some() {
            return Err(WireError::UnexpectedMessage);
        }
        Ok(Self {
            nonce,
            clock_domain: hello.clock_domain,
            last_sequence: hello.sequence,
            action_ids: HashSet::new(),
        })
    }

    /// Validates the next action against the caller's current authority. `None` means stopped.
    pub fn accept_action(
        &mut self,
        frame: &[u8],
        active_epoch: Option<u64>,
    ) -> Result<Action, WireError> {
        let envelope = decode_frame(frame)?;
        if envelope.session_nonce != self.nonce {
            return Err(WireError::Session);
        }
        if self.last_sequence.checked_add(1) != Some(envelope.sequence) {
            return Err(WireError::Sequence);
        }
        if envelope.clock_domain != self.clock_domain || envelope.monotonic_ns.is_none() {
            return Err(WireError::Clock);
        }
        // A well-framed envelope from the peer consumes a sequence even if its action is denied.
        self.last_sequence = envelope.sequence;

        let Some(envelope::Body::Action(action)) = envelope.body else {
            return Err(WireError::UnexpectedMessage);
        };
        if action.id == 0 {
            return Err(WireError::InvalidActionId);
        }
        if self.action_ids.contains(&action.id) {
            return Err(WireError::DuplicateAction);
        }
        if self.action_ids.len() >= MAX_ACTION_IDS {
            return Err(WireError::ActionLimit);
        }
        // An ID is spent on receipt, including when the action is denied.
        self.action_ids.insert(action.id);
        if active_epoch.is_none() || envelope.epoch != active_epoch {
            return Err(WireError::StaleEpoch);
        }
        if action.operation != Operation::Click as i32 {
            return Err(WireError::UnknownOperation);
        }
        Ok(action)
    }
}

#[cfg(test)]
mod tests {
    use super::{envelope::Body, *};

    const NONCE: [u8; 16] = [3; 16];

    fn hello() -> Envelope {
        Envelope {
            version: VERSION,
            session_nonce: NONCE.to_vec(),
            sequence: 1,
            clock_domain: 7,
            monotonic_ns: Some(0),
            epoch: None,
            body: Some(Body::Hello(ClientHello {})),
        }
    }

    fn action(sequence: u64, id: u64, epoch: u64) -> Envelope {
        Envelope {
            sequence,
            monotonic_ns: Some(sequence),
            epoch: Some(epoch),
            body: Some(Body::Action(Action {
                id,
                operation: Operation::Click as i32,
            })),
            ..hello()
        }
    }

    fn session() -> InboundSession {
        InboundSession::open(NONCE, &encode_frame(&hello()).unwrap()).unwrap()
    }

    fn accept(
        session: &mut InboundSession,
        envelope: Envelope,
        active_epoch: Option<u64>,
    ) -> Result<Action, WireError> {
        session.accept_action(&encode_frame(&envelope).unwrap(), active_epoch)
    }

    #[test]
    fn round_trips_big_endian_framed_protobuf() {
        let message = hello();
        let frame = encode_frame(&message).unwrap();
        assert_eq!(frame[..4], (message.encoded_len() as u32).to_be_bytes());
        assert_eq!(decode_frame(&frame), Ok(message));
    }

    #[test]
    fn rejects_bad_lengths() {
        for bytes in [&[][..], &[0, 0, 0], &[0, 0, 0, 0], &[0, 0, 0, 2, 8]] {
            assert_eq!(decode_frame(bytes), Err(WireError::Length));
        }
        let mut frame = encode_frame(&hello()).unwrap();
        frame.push(0);
        assert_eq!(decode_frame(&frame), Err(WireError::Length));

        let mut message = hello();
        message.session_nonce = vec![3; MAX_PAYLOAD_BYTES];
        assert_eq!(encode_frame(&message), Err(WireError::Length));
        let payload = message.encode_to_vec();
        let mut oversized = (payload.len() as u32).to_be_bytes().to_vec();
        oversized.extend_from_slice(&payload);
        assert_eq!(decode_frame(&oversized), Err(WireError::Length));
    }

    #[test]
    fn rejects_malformed_protobuf() {
        // A varint field key without its value.
        assert_eq!(decode_frame(&[0, 0, 0, 1, 8]), Err(WireError::Malformed));
    }

    #[test]
    fn rejects_wrong_version_during_and_after_hello() {
        let mut wrong_hello = hello();
        wrong_hello.version += 1;
        let frame = encode_frame(&wrong_hello).unwrap();
        assert!(matches!(
            InboundSession::open(NONCE, &frame),
            Err(WireError::Version)
        ));

        let mut wrong_action = action(2, 5, 1);
        wrong_action.version += 1;
        assert_eq!(
            accept(&mut session(), wrong_action, Some(1)),
            Err(WireError::Version)
        );
    }

    #[test]
    fn rejects_wrong_session_and_clock() {
        let mut session = session();
        let mut wrong_session = action(2, 5, 1);
        wrong_session.session_nonce = vec![4; 16];
        assert_eq!(
            accept(&mut session, wrong_session, Some(1)),
            Err(WireError::Session)
        );

        let mut wrong_clock = action(2, 5, 1);
        wrong_clock.clock_domain += 1;
        assert_eq!(
            accept(&mut session, wrong_clock, Some(1)),
            Err(WireError::Clock)
        );
        assert_eq!(
            accept(&mut session, action(2, 5, 1), Some(1)).unwrap().id,
            5
        );
    }

    #[test]
    fn rejects_replayed_sequence_and_gaps() {
        let mut session = session();
        assert_eq!(
            accept(&mut session, action(3, 5, 1), Some(1)),
            Err(WireError::Sequence)
        );
        assert_eq!(
            accept(&mut session, action(2, 5, 1), Some(1)).unwrap().id,
            5
        );
        assert_eq!(
            accept(&mut session, action(2, 6, 1), Some(1)),
            Err(WireError::Sequence)
        );
        assert_eq!(
            accept(&mut session, action(3, 6, 1), Some(1)).unwrap().id,
            6
        );
    }

    #[test]
    fn rejects_duplicate_action_at_a_new_sequence_and_epoch() {
        let mut session = session();
        assert_eq!(
            accept(&mut session, action(2, 5, 1), Some(1)).unwrap().id,
            5
        );
        assert_eq!(
            accept(&mut session, action(3, 5, 2), Some(2)),
            Err(WireError::DuplicateAction)
        );
        assert_eq!(
            accept(&mut session, action(4, 6, 2), Some(2)).unwrap().id,
            6
        );
    }

    #[test]
    fn rejects_old_epoch_after_local_stop_and_resume() {
        let mut session = session();
        assert_eq!(
            accept(&mut session, action(2, 5, 1), None),
            Err(WireError::StaleEpoch)
        );
        assert_eq!(
            accept(&mut session, action(3, 6, 1), Some(2)),
            Err(WireError::StaleEpoch)
        );
        assert_eq!(
            accept(&mut session, action(4, 6, 2), Some(2)),
            Err(WireError::DuplicateAction)
        );
        assert_eq!(
            accept(&mut session, action(5, 7, 2), Some(2)).unwrap().id,
            7
        );
    }

    #[test]
    fn rejects_new_ids_when_replay_tracking_is_full() {
        let mut session = session();
        for id in 1..=MAX_ACTION_IDS as u64 {
            assert!(accept(&mut session, action(id + 1, id, 1), Some(1)).is_ok());
        }
        let next = MAX_ACTION_IDS as u64 + 2;
        assert_eq!(
            accept(&mut session, action(next, next, 1), Some(1)),
            Err(WireError::ActionLimit)
        );
        assert_eq!(
            accept(&mut session, action(next + 1, 1, 1), Some(1)),
            Err(WireError::DuplicateAction)
        );
    }

    #[test]
    fn rejects_unknown_operation() {
        let mut message = action(2, 5, 1);
        message.body = Some(Body::Action(Action {
            id: 5,
            operation: 27,
        }));
        assert_eq!(
            accept(&mut session(), message, Some(1)),
            Err(WireError::UnknownOperation)
        );
    }
}
