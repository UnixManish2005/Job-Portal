"""The 15 fixed ML / DL multiple-choice questions asked in every HR mock interview.

The trainer reads each question aloud and ticks the option the student chose.
Answers are marked automatically, one mark each, and added to the HR score:
final score = HR interview (out of 100) + ML/DL questions (out of 15) = out of 115
(see ``src/scoring.py``). Every student gets the same questions in the same
order so results are comparable. Every question has exactly one correct option.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MCQ:
    qid: str
    topic: str
    text: str
    options: tuple[str, str, str, str]
    answer: int          # index into options
    explanation: str


@dataclass(frozen=True)
class Topic:
    key: str
    name: str
    practice: str        # suggestion shown when the topic is weak


TOPICS: dict[str, Topic] = {t.key: t for t in (
    Topic("ml", "Machine learning",
          "Revise supervised vs unsupervised learning, train/test splits, overfitting and common metrics; build one small model."),
    Topic("dl", "Deep learning",
          "Revise neural-network basics: activation functions, backpropagation, CNNs vs RNNs, dropout, epochs and transfer learning."),
)}

QUESTIONS: tuple[MCQ, ...] = (
    # ---------------------------------------------------------------- Machine learning
    MCQ("ml01", "ml", "Supervised learning uses…",
        ("labelled data (inputs with known outputs)", "only unlabelled data", "no data", "only images"), 0,
        "Supervised models learn from examples with known target values."),
    MCQ("ml02", "ml", "Predicting a house price (a number) is which type of problem?",
        ("Regression", "Classification", "Clustering", "Association"), 0,
        "Predicting a continuous number is regression."),
    MCQ("ml03", "ml", "Which algorithm is commonly used for clustering?",
        ("K-means", "Linear regression", "Logistic regression", "Naive Bayes"), 0,
        "K-means groups unlabelled data into clusters."),
    MCQ("ml04", "ml", "A model that performs very well on training data but poorly on new data is…",
        ("overfitting", "underfitting", "well generalised", "normalised"), 0,
        "Overfitting means it memorised the training data instead of learning general patterns."),
    MCQ("ml05", "ml", "Why do we keep a separate test set?",
        ("To evaluate the model on data it has not seen", "To train the model faster", "To increase training data",
         "To remove outliers"), 0,
        "The test set estimates how the model performs on new data."),
    MCQ("ml06", "ml", "When is accuracy a misleading metric?",
        ("When the classes are highly imbalanced", "When the dataset is large", "When features are scaled",
         "When using cross-validation"), 0,
        "With 95% of one class, predicting that class always gives 95% accuracy but a useless model."),
    MCQ("ml07", "ml", "Which of these is a classification metric?",
        ("F1 score", "Mean squared error", "Mean absolute error", "R-squared"), 0,
        "F1 combines precision and recall for classification; the others are regression metrics."),
    MCQ("ml10", "ml", "Which algorithm is commonly used for binary classification and outputs probabilities using a sigmoid function?",
        ("Logistic regression", "K-means", "Linear regression", "PCA"), 0,
        "Logistic regression applies a sigmoid to produce a probability between 0 and 1."),
    # ---------------------------------------------------------------- Deep learning
    MCQ("dl01", "dl", "Which activation function is most commonly used in the hidden layers of deep neural networks?",
        ("ReLU", "Softmax", "Linear (identity)", "Step function"), 0,
        "ReLU is simple, fast and reduces the vanishing-gradient problem in hidden layers."),
    MCQ("dl02", "dl", "What is backpropagation used for?",
        ("Calculating gradients so the network's weights can be updated", "Splitting data into train and test sets",
         "Adding more layers to a network", "Normalising input images"), 0,
        "Backpropagation computes the gradient of the loss with respect to each weight."),
    MCQ("dl03", "dl", "Convolutional neural networks (CNNs) are mainly used for…",
        ("image data", "tabular accounting data", "sorting lists", "database queries"), 0,
        "Convolutions detect local patterns such as edges and shapes in images."),
    MCQ("dl05", "dl", "What does dropout do during training?",
        ("Randomly switches off some neurons to reduce overfitting", "Removes rows with missing values",
         "Stops training early", "Deletes the worst layer"), 0,
        "Dropout prevents the network relying too much on particular neurons."),
    MCQ("dl06", "dl", "In deep learning, one epoch means…",
        ("one full pass over the entire training dataset", "one weight update", "one layer of the network",
         "one test prediction"), 0,
        "An epoch is one complete pass through all training examples."),
    MCQ("dl08", "dl", "A softmax output layer is typically used for…",
        ("multi-class classification (probabilities that sum to 1)", "regression of a single number",
         "clustering", "reducing image size"), 0,
        "Softmax turns scores into class probabilities that add up to 1."),
    MCQ("dl09", "dl", "What is transfer learning?",
        ("Reusing a model pre-trained on one task as the starting point for a new task",
         "Moving a model file to another computer", "Training two models at the same time",
         "Converting a model from Python to Java"), 0,
        "e.g. fine-tuning a pre-trained image or language model on your own data."),
)

QUESTIONS_BY_ID: dict[str, MCQ] = {q.qid: q for q in QUESTIONS}

# Every interview asks all of these, in this order (8 machine learning + 7 deep learning).
QUIZ_QUESTION_IDS: tuple[str, ...] = tuple(q.qid for q in QUESTIONS)
QUIZ_SIZE = len(QUIZ_QUESTION_IDS)  # 15 marks

# Recorded when the student does not answer or says they do not know (marked incorrect).
NO_ANSWER = "No answer / don't know"
